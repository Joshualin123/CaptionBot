"""Windows audio device discovery through the SoundCard (WASAPI) library."""

from __future__ import annotations

from typing import Any


class AudioDeviceError(RuntimeError):
    """No usable loopback device was found."""


def _soundcard() -> Any:
    try:
        import soundcard as sc  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on the host
        raise AudioDeviceError(f"soundcard is not available: {exc}") from exc
    return sc


def _loopbacks(sc: Any) -> list[Any]:
    return [m for m in sc.all_microphones(include_loopback=True) if getattr(m, "isloopback", False)]


def list_devices() -> dict[str, Any]:
    """Return the playback devices and the loopback endpoints of this machine."""
    sc = _soundcard()
    try:
        default_speaker = sc.default_speaker()
        default_name = default_speaker.name if default_speaker else None
    except Exception:
        default_name = None

    speakers: list[dict[str, Any]] = []
    try:
        speakers = [{"name": s.name, "default": s.name == default_name} for s in sc.all_speakers()]
    except Exception:
        pass

    loopbacks: list[dict[str, Any]] = []
    for mic in _loopbacks(sc):
        try:
            channels = int(getattr(mic, "channels", 2) or 2)
        except Exception:
            channels = 2
        loopbacks.append(
            {
                "name": mic.name,
                "channels": channels,
                "default": bool(default_name and mic.name.casefold() == str(default_name).casefold()),
            }
        )

    return {"default_speaker": default_name, "speakers": speakers, "loopback": loopbacks}


def resolve_loopback(name: str | None = None) -> tuple[str, Any]:
    """Find the loopback endpoint for a speaker name, or for the default speaker.

    Returns ``(speaker_name, microphone)``. Raises AudioDeviceError when nothing
    matches, with the available endpoint names in the message.
    """
    sc = _soundcard()
    try:
        speaker = sc.default_speaker()
    except Exception as exc:
        raise AudioDeviceError(f"no default playback device: {exc}") from exc
    speaker_name = speaker.name if speaker else "unknown"
    mics = _loopbacks(sc)

    if name:
        for mic in mics:
            if mic.name.casefold() == name.casefold():
                return speaker_name, mic
        for mic in mics:
            if name.casefold() in mic.name.casefold() or mic.name.casefold() in name.casefold():
                return speaker_name, mic

    for mic in mics:
        if mic.name.casefold() == speaker_name.casefold():
            return speaker_name, mic
    for mic in mics:
        if speaker_name.casefold() in mic.name.casefold() or mic.name.casefold() in speaker_name.casefold():
            return speaker_name, mic
    if len(mics) == 1:
        return speaker_name, mics[0]

    available = [mic.name for mic in mics] or "none found"
    raise AudioDeviceError(
        f"no loopback endpoint for '{speaker_name}' (available: {available}). "
        "Play something, then restart capture."
    )
