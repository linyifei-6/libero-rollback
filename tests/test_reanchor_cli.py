from reanchor.__main__ import main

from libero_rollback.window_matrix import DEFAULT_C_MATRIX


def test_cli_loads_native_ac_and_ie_cases():
    from pathlib import Path

    from libero_rollback.matrices import load_b_matrix

    matrix = Path(__file__).resolve().parents[1] / "dataset/matrices/b-matrix.csv"

    assert "b-goal-t000-c0" in {x.case_id for x in load_b_matrix(matrix).cases}
    assert "d-l10-t000-early-l0" in {
        x.case_id
        for x in __import__("libero_rollback.window_matrix", fromlist=["load_window_matrix"])
        .load_window_matrix(DEFAULT_C_MATRIX)
        .cases
    }


def test_cli_rejects_short_repair_budget(tmp_path):
    import json

    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"repair_steps": 100}))
    try:
        main(
            [
                "--case",
                "b-goal-t000-c0",
                "--backend",
                "unknown",
                "--policy",
                "none",
                "--settings",
                str(settings),
                "--output",
                str(tmp_path / "run"),
            ]
        )
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("expected recovery-window validation")
