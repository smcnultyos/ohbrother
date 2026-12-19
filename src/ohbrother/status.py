"""Parse 32-byte Brother QL-800 status packets."""

from __future__ import annotations
from .exceptions import StatusError, TapeMismatchError
from .labels import LABELS

STATUS_TYPES: dict[int, str] = {
    0x00: "ready",
    0x01: "print_completed",
    0x02: "error",
    0x04: "turned_off",
    0x05: "notification",
    0x06: "phase_change",
}

# byte [8]
ERROR1_BITS: dict[int, str] = {
    0: "no_media",
    1: "end_of_media",
    2: "cutter_jam",
    3: "weak_batteries",
    4: "printer_in_use",
    5: "printer_turned_off",
    6: "high_voltage_adapter",
    7: "fan_motor_error",
}

# byte [9]
ERROR2_BITS: dict[int, str] = {
    0: "replace_media",
    1: "expansion_buffer_full",
    2: "transmission_error",
    3: "communication_buffer_full",
    4: "cover_open",
    5: "cancel_key",
    6: "media_cannot_be_fed",
    7: "system_error",
}

# byte [11]. The raster reference lists 0x4A/0x4B, but a live QL-800 sent 0x0A.
MEDIA_TYPES: dict[int, str] = {
    0x00: "no_media",
    0x0A: "continuous",
    0x4A: "continuous",
    0x0B: "die_cut",
    0x4B: "die_cut",
}

# byte [22], for status_type "notification"
NOTIFICATIONS: dict[int, str] = {
    0x03: "cooling_started",
    0x04: "cooling_finished",
}

# byte [25] bit 7: two-color (black+red) tape
TWO_COLOR_TEXT_COLOR_FLAG = 0x80


def parse_status(data: bytes) -> dict:
    # Canonical header: 0x80 0x20 0x42 ("B80 B")
    if len(data) < 32 or data[0] != 0x80 or data[1] != 0x20 or data[2] != 0x42:
        return {
            "valid": False,
            "raw_hex": data.hex() if data else "",
            "errors": [],
        }

    e1 = [v for k, v in ERROR1_BITS.items() if data[8] & (1 << k)]
    e2 = [v for k, v in ERROR2_BITS.items() if data[9] & (1 << k)]

    # Bytes [3:5] are device-dependent model bytes encoded as ASCII digits
    # e.g. QL-800 → 0x34 0x38 → "48"
    model_code = chr(data[3]) + chr(data[4])

    return {
        "valid": True,
        "model_code": model_code,
        "media_width_mm": data[10],
        "media_length_mm": data[17],
        "media_type": MEDIA_TYPES.get(data[11], hex(data[11])),
        "status_type": STATUS_TYPES.get(data[18], hex(data[18])),
        "phase": "printing" if data[19] == 0x01 else "receiving",
        "notification": NOTIFICATIONS.get(data[22]),
        "errors": e1 + e2,
        "tape_color": data[24],
        "text_color": data[25],
        "two_color_tape": bool(data[25] & TWO_COLOR_TEXT_COLOR_FLAG),
        "raw_hex": data.hex(),
    }


def raise_for_error(status: dict) -> None:
    """Raise StatusError if a status packet is invalid or reports a failure.

    The printer can report an error with no error bits set (single-color data
    on two-color tape does this), so status_type is checked as well.
    """
    if not status.get("valid"):
        raise StatusError(["invalid status packet"], status)
    if status["errors"]:
        raise StatusError(status["errors"], status)
    if status["status_type"] in ("error", "turned_off"):
        raise StatusError([f"{status['status_type']} (no error bits set)"], status)


def validate_preflight(status: dict, red: bool, label: str) -> None:
    """Raise unless the printer is healthy and loaded with media for label."""
    if label not in LABELS:
        raise ValueError(f"Unknown label: {label!r}. Run 'ohbrother list-labels'.")
    spec = LABELS[label]

    raise_for_error(status)

    if status["media_type"] == "no_media":
        raise StatusError(["no_media"], status)

    # Round labels report the same media type as rectangular die-cuts.
    wanted = (
        "continuous" if spec.form_factor == "endless" else "die_cut",
        *spec.tape_size,
    )
    loaded = (
        status["media_type"],
        status["media_width_mm"],
        status["media_length_mm"],
    )
    if wanted != loaded:
        raise TapeMismatchError(
            f"Label {label!r} needs {_describe_media(*wanted)} media, "
            f"but {_describe_media(*loaded)} is loaded."
        )

    if status["two_color_tape"] and not red:
        raise TapeMismatchError(
            f"Installed tape is two-color (text_color={hex(status['text_color'])}) "
            f"but red=False. Use PrintOptions(label='62red', red=True)."
        )
    if (red or spec.two_color) and not status["two_color_tape"]:
        raise TapeMismatchError(
            "Two-color printing was requested, but the installed tape is "
            "single-color. Use PrintOptions(label='62', red=False)."
        )


def _describe_media(media_type: str, width: int, length: int) -> str:
    size = f"{width}x{length}mm" if length else f"{width}mm"
    return f"{size} {media_type.replace('_', '-')}"
