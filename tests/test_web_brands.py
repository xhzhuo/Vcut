"""Brand and upload validation tests."""

from fastapi import HTTPException

from vcut.web.paths import validate_upload_filename

def test_upload_xlsx_requires_expected_manual_filename() -> None:
    try:
        validate_upload_filename("plan.xlsx")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "切片方案.xlsx" in exc.detail
    else:
        raise AssertionError("expected HTTPException")

