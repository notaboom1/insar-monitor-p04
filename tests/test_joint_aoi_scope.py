from test_joint_iw import data
from insar_monitor.desktop_joint import plan_joint
from insar_monitor.desktop_multi_iw import plan_area


def test_joint_preparation_keeps_selected_area(tmp_path):
    body = data(tmp_path, "sbas")
    area = plan_area(body["area"])
    children, scene = plan_joint(area, body)
    expected = {"space": "wgs84", "bbox": area["bbox"]}
    assert scene["bbox"] == area["bbox"]
    assert children
    for child in children.values():
        assert child["pixel_roi"] == expected
        assert child["kind"] == "safe_coreg"
        assert not any(k in child for k in ("connections", "pairs", "ps_execution"))
