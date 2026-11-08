"""The committed schema must match protocol.py (regenerate with: python -m amr_cockpit.protocol > schema/protocol.schema.json)."""
import json
import pathlib

from amr_cockpit import protocol

SCHEMA = pathlib.Path(__file__).resolve().parent.parent / "schema" / "protocol.schema.json"


def test_schema_file_is_up_to_date():
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == protocol.json_schema()


def test_client_messages_are_validated():
    assert protocol.client_msg.validate_json('{"t": "keys", "up": true}').up
    for bad in ['{"t": "speak", "text": ""}', '{"t": "lights", "which": "front", "intensity": 300}', '{"t": "nope"}']:
        try:
            protocol.client_msg.validate_json(bad)
        except Exception:  # noqa: BLE001
            continue
        raise AssertionError(f"accepted {bad}")
