from schemas import ConfidenceBreakdown, ConfidenceCheckItem


class ConfidenceScoreService:
    """Report evidence checks without collapsing them into an unsupported score."""

    def compute(self, original_ms, optimized_ms, original_plan, optimized_plan,
                preview_rows, analysis_engine, index_applied) -> ConfidenceBreakdown:
        return ConfidenceBreakdown(
            score=None,
            level="UNAVAILABLE",
            checklist=[
                ConfidenceCheckItem(
                    label="Execution timings are direct measurements from the SQLite sandbox",
                    passed=True,
                    impact="Evidence type: measured",
                ),
                ConfidenceCheckItem(
                    label="A controlled statistical comparison with repeated paired samples is not available for this result",
                    passed=False,
                    impact="Improvement significance: unavailable",
                ),
            ],
            penalties=["No calibrated confidence scoring model is available."],
        )
