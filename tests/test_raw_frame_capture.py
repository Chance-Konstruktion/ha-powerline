from __future__ import annotations

from custom_components.powerline.homeplug._base import _HomeplugBase


def _response(source: bytes, mmtype: int = 0x0015) -> bytes:
    destination = bytes.fromhex("02504c4200fe")
    return (
        destination + source + (0x88E1).to_bytes(2, "big")
        + bytes((1,)) + mmtype.to_bytes(2, "little") + bytes(2)
    )


def test_raw_frame_capture_is_off_until_explicitly_enabled():
    base = _HomeplugBase(interface="fake0")
    frame = _response(bytes.fromhex("02504c420001"))

    assert base.raw_frame_snapshot() == ()
    base._record_raw_frame(frame)
    # The transport recorder also refuses outbound request MMTYPEs.
    base._record_raw_frame(_response(bytes.fromhex("02504c420001"), 0x0014))
    assert base.raw_frame_snapshot() == ()

    base.set_raw_frame_capture(True)
    base._record_raw_frame(frame)
    snapshot = base.raw_frame_snapshot()
    assert len(snapshot) == 1
    assert snapshot[0]["frame"] == frame
    assert snapshot[0]["adapter_mac"] == "02:50:4C:42:00:01"


def test_raw_frame_capture_is_bounded_per_adapter_and_disable_clears_buffer():
    base = _HomeplugBase(interface="fake0")
    base.set_raw_frame_capture(True)
    one = bytes.fromhex("02504c420001")
    two = bytes.fromhex("02504c420002")

    for _ in range(40):
        base._record_raw_frame(_response(one))
    for _ in range(3):
        base._record_raw_frame(_response(two))

    snapshot = base.raw_frame_snapshot()
    one_rows = [row for row in snapshot if row["adapter_mac"].endswith("01")]
    two_rows = [row for row in snapshot if row["adapter_mac"].endswith("02")]
    assert len(one_rows) == 32
    assert len(two_rows) == 3

    base.set_raw_frame_capture(False)
    assert base.raw_frame_snapshot() == ()
    base._record_raw_frame(_response(one))
    assert base.raw_frame_snapshot() == ()
