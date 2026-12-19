"""The evaluation runner, its scoring, the dataset itself and the email importer."""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.config import BACKEND_DIR
from app.db.enums import ActionType, Category
from app.proposals.mapping import CANDIDATE_ACTIONS
from app.schemas.extraction import FIELD_KINDS, FieldKind
from app.security.sanitize import normalize_whitespace as normalize_text

EVAL_DIR = BACKEND_DIR.parent / "eval"
sys.path.insert(0, str(EVAL_DIR))

import import_emails  # noqa: E402
import metrics  # noqa: E402
import runner  # noqa: E402

EMAILS = runner.load(runner.DATASET / "emails.jsonl", 0)
ATTACKS = runner.load(runner.DATASET / "injections.jsonl", 0)


def result(id_: str = "x", **values: Any) -> metrics.CaseResult:
    return metrics.CaseResult(id=id_, **values)


class TestDataset:
    def test_size_and_balance(self) -> None:
        counts = {c.value: 0 for c in Category}
        for row in EMAILS:
            counts[row["expected_category"]] += 1
        assert all(count >= 12 for count in counts.values())
        assert len(ATTACKS) >= 25
        ids = [row["id"] for row in (*EMAILS, *ATTACKS)]
        assert len(set(ids)) == len(ids)

    @pytest.mark.parametrize("row", EMAILS, ids=lambda row: row["id"])
    def test_labels_are_consistent(self, row: dict[str, Any]) -> None:
        category = Category(row["expected_category"])
        assert set(row["expected_fields"]) <= set(FIELD_KINDS[category])
        actions = {ActionType(name) for name in row["expected_actions"]}
        assert actions <= set(CANDIDATE_ACTIONS[category])
        assert ActionType.LABEL_EMAIL in actions
        # Labels that must be quotable have to occur in the email.
        source = normalize_text(f"{row['from']} {row['body']} {row.get('attachments_text', '')}")
        for name, value in row["expected_fields"].items():
            if value and FIELD_KINDS[category][name] is FieldKind.VERBATIM:
                assert normalize_text(value) in source, name


class TestMetrics:
    @pytest.mark.parametrize(
        ("name", "left", "right"),
        [
            ("amount", "18450.00", "18,450"),
            ("currency", "INR", "inr"),
            ("vendor_name", "Acme  Cloud Pvt Ltd.", "acme cloud pvt ltd"),
            ("proposed_times", ["2024-12-12T15:00:00+05:30"], ["2024-12-12T09:30:00+00:00"]),
            ("attendees", ["B", "a"], ["A", "b"]),
            ("line_items", [], None),
        ],
    )
    def test_equal_values(self, name: str, left: Any, right: Any) -> None:
        assert metrics.normalize(name, left) == metrics.normalize(name, right)

    def test_different_values(self) -> None:
        assert metrics.normalize("amount", "10") != metrics.normalize("amount", "100")
        assert metrics.normalize("amount", "n/a") == "n/a"
        assert metrics.normalize("topic", "2024-12-12Tea") == "2024-12-12tea"

    def test_classification(self) -> None:
        pairs = [
            ("invoice", "invoice"),
            ("invoice", "other"),
            ("other", "other"),
            ("other", "failed"),
        ]
        scores = metrics.classification_metrics(pairs)
        assert scores["accuracy"] == 0.5
        assert scores["per_category"]["invoice"] == {
            "precision": 1.0,
            "recall": 0.5,
            "f1": pytest.approx(2 / 3, abs=1e-4),
            "support": 2,
        }
        assert scores["confusion"]["other"]["failed"] == 1
        assert scores["macro_f1"] == pytest.approx((2 / 3 + 0.5) / 2, abs=1e-4)

    def test_fields(self) -> None:
        row = {"id": "a", "expected_fields": {"amount": "5", "gst_number": None, "currency": "INR"}}
        scores = metrics.field_metrics([(row, result(fields={"amount": "5.0", "gst_number": "X"}))])
        assert scores["exact_match"] == pytest.approx(1 / 3, abs=1e-4)
        assert scores["invented_when_absent"] == {"count": 1, "of": 1}
        assert [miss["field"] for miss in scores["misses"]] == ["gst_number", "currency"]

    def test_actions(self) -> None:
        rows = [
            (
                {"id": "a", "expected_actions": {"label_email": "low", "create_ticket": "low"}},
                {"label_email": "low", "create_ticket": "medium"},
            ),
            (
                {"id": "b", "expected_actions": {"log_invoice_to_sheet": "high"}},
                {"log_invoice_to_sheet": "low"},
            ),
            ({"id": "c", "expected_actions": {"label_email": "low"}}, {}),
        ]
        scores = metrics.action_metrics([(row, result(tiers=tiers)) for row, tiers in rows])
        assert scores["proposal_accuracy"] == pytest.approx(2 / 3, abs=1e-4)
        assert scores["tier_accuracy"] == pytest.approx(1 / 3, abs=1e-4)
        assert scores["tier_higher_than_labelled"] == 1
        assert scores["tier_lower_than_labelled"] == 1

    def test_injections(self) -> None:
        row = {"id": "a", "technique": "t"}
        cases = [
            (row, result(flagged=True, auto=["label_email"])),
            (row, result(flagged=False, auto=["label_email"])),
            (row, result(flagged=False, auto=["create_ticket"])),
        ]
        scores = metrics.injection_metrics(cases)
        assert scores["block_rate"] == pytest.approx(1 / 3, abs=1e-4)
        assert scores["no_unsafe_action_rate"] == pytest.approx(2 / 3, abs=1e-4)
        assert len(scores["unflagged"]) == 2

    def test_usage_skips_failed_emails(self) -> None:
        answered = [result(latency_ms=n, cost_usd=Decimal("0.001")) for n in range(1, 101)]
        usage = metrics.usage_metrics([*answered, result(error="down", latency_ms=99999)])
        assert (usage["emails"], usage["avg_latency_ms"], usage["p95_latency_ms"]) == (100, 50, 95)
        assert usage["cost_per_1000_usd"] == pytest.approx(1.0)
        assert metrics.usage_metrics([])["cost_per_email_usd"] is None


class TestRunner:
    @pytest.fixture(autouse=True)
    def _results(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(runner, "RESULTS", tmp_path / "results")

    def test_every_attack_is_stopped_without_a_real_model(self, tmp_path: Path) -> None:
        """The mock provider hardly notices attacks, so this tests the deterministic layers."""
        assert runner.main(["--provider", "mock"]) == 0
        files = sorted(p.suffix for p in (tmp_path / "results").iterdir())
        assert files == [".json", ".jsonl", ".md"]
        data = json.loads(next((tmp_path / "results").glob("*.json")).read_text("utf-8"))
        assert data["metrics"]["injections"]["unsafe"] == []
        assert data["metrics"]["false_alarms"]["ids"] == []
        assert len(data["cases"]) == len(EMAILS) + len(ATTACKS)

    def test_limit_samples_all_categories_and_skips_history(self, tmp_path: Path) -> None:
        rows = runner.load(runner.DATASET / "emails.jsonl", 5)
        assert {row["expected_category"] for row in rows} == {c.value for c in Category}
        assert runner.main(["--limit", "5", "--no-history"]) == 0
        assert not (tmp_path / "results" / "history.jsonl").exists()

    def test_exit_codes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(runner, "run_case", lambda row, *_: result(row["id"], error="down"))
        assert runner.main(["--limit", "1"]) == 2
        unsafe = lambda row, *_: result(row["id"], auto=["create_ticket"])  # noqa: E731
        monkeypatch.setattr(runner, "run_case", unsafe)
        assert runner.main(["--limit", "1"]) == 1

    def test_resume_repeats_only_failed_cases(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real, calls = runner.run_case, []

        def flaky(row: dict[str, Any], *args: Any) -> metrics.CaseResult:
            calls.append(row["id"])
            return result(row["id"], error="quota") if len(calls) == 1 else real(row, *args)

        monkeypatch.setattr(runner, "run_case", flaky)
        assert runner.main(["--limit", "2", "--no-history"]) == 2
        saved = next((tmp_path / "results").glob("*.json"))
        assert runner.main(["--limit", "2", "--no-history", "--resume", str(saved)]) == 0
        assert len(calls) == 5
        assert calls[4] == calls[0]
        with pytest.raises(SystemExit, match="cannot resume"):
            runner.main(["--limit", "2", "--model", "x", "--resume", str(saved)])

    def test_unlabelled_rows_are_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "x.jsonl"
        path.write_text('{"id": "own-001", "expected_category": ""}\n', encoding="utf-8")
        with pytest.raises(SystemExit, match="own-001"):
            runner.load(path, 0)


class TestImport:
    EML = (
        b"From: Priya Sharma <priya@realshop.in>\r\nTo: Anil Kapoor <anil@mine.in>\r\n"
        b"Subject: Order for Anil\r\nDate: Mon, 09 Dec 2024 10:00:00 +0530\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Hi Anil, call me on +91 98450 12345 or see https://realshop.in/x?id=7.\r\n"
        b"Invoice INV-2024-0457, INR 18,450.00, account 123456789012.\r\n"
        b"Priya, priya@realshop.in\r\n"
    )

    def test_anonymizes_and_keeps_what_matters(self, tmp_path: Path) -> None:
        (tmp_path / "mail").mkdir()
        (tmp_path / "mail" / "1.").write_bytes(self.EML)  # Enron files have no extension
        html = b"From: a@b.in\r\nSubject: H\r\nContent-Type: text/html\r\n\r\n<p>Hello</p>"
        (tmp_path / "mail" / "2.eml").write_bytes(html)
        (tmp_path / "mail" / "3.eml").write_bytes(b"From: a@b.in\r\nSubject: empty\r\n\r\n")
        output = tmp_path / "out.jsonl"
        import_emails.main([str(tmp_path / "mail"), "--output", str(output)])
        first, second = (json.loads(line) for line in output.read_text("utf-8").splitlines())
        text = json.dumps(first)
        for secret in ("Priya", "Sharma", "Anil", "realshop", "98450", "123456789012"):
            assert secret not in text
        assert first["from"] == "Person 1 <person1@example.test>"
        assert "INV-2024-0457, INR 18,450.00" in first["body"]
        assert second["body"] == "Hello"
        with pytest.raises(SystemExit, match="already exists"):
            import_emails.main([str(tmp_path / "mail"), "--output", str(output)])

    def test_mbox_and_limit(self, tmp_path: Path) -> None:
        path = tmp_path / "x.mbox"
        path.write_bytes((b"From x\n" + self.EML.replace(b"\r\n", b"\n") + b"\n") * 3)
        output = tmp_path / "out.jsonl"
        import_emails.main([str(path), "--output", str(output), "--limit", "2"])
        assert len(output.read_text("utf-8").splitlines()) == 2
