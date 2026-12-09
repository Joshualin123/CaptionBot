"""NLLB-200 translator: PyTorch, or CTranslate2 when a converted model exists.

Both paths are local and free. The PyTorch path is the simplest to set up; the
CTranslate2 path runs the same model with int8 quantization and no torch at
runtime (set CAPTIONBOT_NLLB_CT2_DIR to the converted folder).
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

from ..languages import nllb_code
from .base import TranslatorError

log = logging.getLogger(__name__)

_INSTALL_HINT = (
    "NLLB-200 is not installed. Run: pip install torch transformers sentencepiece "
    "(CPU or CUDA), or convert the model once with ct2-transformers-converter and "
    "set CAPTIONBOT_NLLB_CT2_DIR. Set translation.engine to 'passthrough' to test "
    "the pipeline without a model."
)


class NLLBTranslator:
    name = "nllb"

    def __init__(
        self,
        *,
        model: str = "facebook/nllb-200-distilled-600M",
        device: str = "auto",
        max_length: int = 256,
        ct2_dir: str | None = None,
    ) -> None:
        self.model_name = model
        self.device_pref = device
        self.max_length = int(max_length)
        self.ct2_dir = ct2_dir or os.environ.get("CAPTIONBOT_NLLB_CT2_DIR")
        self._tokenizer: Any = None
        self._torch: Any = None
        self._model: Any = None
        self._ct2: Any = None
        self._mode: str | None = None
        self._error: str | None = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._mode is not None and self._error is None

    @property
    def error(self) -> str | None:
        return self._error

    def _device(self) -> str:
        device = (self.device_pref or "auto").lower()
        if device != "auto":
            return device
        try:
            import torch

            return "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            return "cpu"

    def load(self) -> None:
        if self._mode is not None:
            return
        with self._lock:
            if self._mode is not None:
                return
            try:
                from transformers import AutoTokenizer
            except Exception as exc:
                self._error = f"{_INSTALL_HINT} ({exc})"
                raise TranslatorError(self._error) from exc

            ct2_dir = Path(self.ct2_dir) if self.ct2_dir else None
            if ct2_dir is not None and ct2_dir.is_dir():
                try:
                    import ctranslate2

                    self._tokenizer = AutoTokenizer.from_pretrained(self.model_name)
                    self._ct2 = ctranslate2.Translator(str(ct2_dir), device=self._device(), compute_type="int8")
                    self._mode = "ct2"
                    log.info("NLLB loaded from %s (ctranslate2)", ct2_dir)
                    return
                except Exception as exc:
                    log.warning("could not load converted NLLB model: %s", exc)

            try:
                import torch
                from transformers import AutoModelForSeq2SeqLM
            except Exception as exc:
                self._error = f"{_INSTALL_HINT} ({exc})"
                raise TranslatorError(self._error) from exc

            try:
                device = self._device()
                self._tokenizer = AutoTokenizer.from_pretrained(self.model_name)
                dtype = torch.float16 if device == "cuda" else torch.float32
                model = AutoModelForSeq2SeqLM.from_pretrained(
                    self.model_name, **self._dtype_kwargs(dtype)
                )
                model.to(device)
                model.eval()
                self._torch = torch
                self._model = model
                self._mode = "torch"
                log.info("NLLB loaded: %s (%s)", self.model_name, device)
            except Exception as exc:
                self._error = f"Could not load NLLB model '{self.model_name}': {exc}"
                raise TranslatorError(self._error) from exc

    @staticmethod
    def _dtype_kwargs(dtype: Any) -> dict[str, Any]:
        """transformers 4.56 renamed ``torch_dtype`` to ``dtype``."""
        try:
            from packaging.version import Version
            from transformers import __version__ as version

            if Version(version.split("+")[0]) >= Version("4.56"):
                return {"dtype": dtype}
        except Exception:
            pass
        return {"torch_dtype": dtype}

    def translate(self, texts: list[str], *, source: str | None, target: str) -> list[str]:
        if not texts:
            return []
        self.load()
        src = nllb_code(source)
        tgt = nllb_code(target)
        try:
            with self._lock:
                self._tokenizer.src_lang = src
                if self._mode == "ct2":
                    out = self._translate_ct2(texts, tgt)
                else:
                    out = self._translate_torch(texts, tgt)
            self._error = None
            return out
        except TranslatorError:
            raise
        except Exception as exc:
            self._error = f"Translation failed: {exc}"
            raise TranslatorError(self._error) from exc

    def _translate_ct2(self, texts: list[str], tgt: str) -> list[str]:
        tokenizer = self._tokenizer
        batches = [tokenizer.convert_ids_to_tokens(tokenizer.encode(text)) for text in texts]
        results = self._ct2.translate_batch(
            batches,
            target_prefix=[[tgt] for _ in batches],
            beam_size=2,
            max_decoding_length=self.max_length,
        )
        out: list[str] = []
        for result in results:
            tokens = result.hypotheses[0]
            if tokens and tokens[0] == tgt:
                tokens = tokens[1:]
            text = tokenizer.decode(tokenizer.convert_tokens_to_ids(tokens), skip_special_tokens=True)
            out.append(text.strip())
        return out

    def _translate_torch(self, texts: list[str], tgt: str) -> list[str]:
        tokenizer = self._tokenizer
        torch = self._torch
        forced = tokenizer.convert_tokens_to_ids(tgt)
        if forced is None or forced == tokenizer.unk_token_id:
            raise TranslatorError(f"NLLB has no language token for target '{tgt}'")
        encoded = tokenizer(
            texts,
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=512,
        )
        device = next(self._model.parameters()).device
        encoded = {key: value.to(device) for key, value in encoded.items()}
        with torch.inference_mode():
            generated = self._model.generate(
                **encoded,
                forced_bos_token_id=forced,
                max_length=self.max_length,
                num_beams=2,
            )
        return [text.strip() for text in tokenizer.batch_decode(generated, skip_special_tokens=True)]

    def close(self) -> None:
        self._model = None
        self._ct2 = None
        self._mode = None
