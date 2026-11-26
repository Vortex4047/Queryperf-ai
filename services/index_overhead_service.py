import math
import re
from schemas import IndexOverheadReport, SingleIndexOverhead


class IndexOverheadService:
    """Estimates physical B-Tree index storage footprint, write amplification, and ROI efficiency."""

    PAGE_SIZE_BYTES = 4096
    B_TREE_FILL_FACTOR = 0.70  # Typical B-tree average page utilization

    @classmethod
    def estimate_overhead(
        cls,
        ddl_schema: str,
        index_commands: list[str],
        total_rows: int = 1200,
        read_speedup_percent: float = 0.0,
    ) -> IndexOverheadReport:
        if not index_commands:
            return IndexOverheadReport(
                total_index_size_kb=0.0,
                table_size_kb=round((total_rows * 180) / 1024, 1),
                index_to_table_ratio_percent=0.0,
                estimated_insert_overhead_percent=0.0,
                estimated_update_overhead_percent=0.0,
                roi_efficiency_ratio=0.0,
                deployment_verdict="NO_INDEXES_APPLIED",
                verdict_badge="NO OVERHEAD",
                indexes=[],
                recommendations=["No secondary indexes are currently applied."],
            )

        # Baseline table estimate: ~180 bytes per row average
        table_size_bytes = total_rows * 180
        table_size_kb = round(table_size_bytes / 1024, 1)

        total_index_bytes = 0
        total_insert_penalty = 0.0
        total_update_penalty = 0.0
        single_reports: list[SingleIndexOverhead] = []

        for cmd in index_commands:
            # Parse table and columns from CREATE INDEX ... ON table (col1, col2)
            match = re.search(r"ON\s+([`\"\w]+)\s*\(([^)]+)\)", cmd, re.IGNORECASE)
            table_name = match.group(1).strip('`"') if match else "unknown"
            cols_raw = match.group(2) if match else "id"
            cols = [c.strip().strip('`"') for c in cols_raw.split(",")]

            # Calculate key size
            # 8 bytes rowid + 8 bytes header + ~16 bytes average column key
            key_size_bytes = 16 + (len(cols) * 16)
            usable_page_bytes = int(cls.PAGE_SIZE_BYTES * cls.B_TREE_FILL_FACTOR)
            keys_per_page = max(10, usable_page_bytes // key_size_bytes)
            leaf_pages = max(1, math.ceil(total_rows / keys_per_page))

            # B-Tree depth (root + intermediate + leaves)
            fanout = max(2, keys_per_page)
            tree_depth = max(1, math.ceil(math.log(max(total_rows, 2), fanout)) + 1)
            interior_pages = max(1, math.ceil(leaf_pages / fanout))
            total_pages = leaf_pages + interior_pages
            index_bytes = total_pages * cls.PAGE_SIZE_BYTES
            index_kb = round(index_bytes / 1024, 1)

            total_index_bytes += index_bytes

            # Write penalty per index
            # Each index adds ~7% latency overhead on inserts, and ~5% on updates affecting indexed columns
            insert_penalty = round(5.0 + (len(cols) * 2.5), 1)
            update_penalty = round(3.5 + (len(cols) * 1.5), 1)
            total_insert_penalty += insert_penalty
            total_update_penalty += update_penalty

            idx_name_match = re.search(r"INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"\w]+)", cmd, re.IGNORECASE)
            idx_name = idx_name_match.group(1).strip('`"') if idx_name_match else "idx_custom"

            single_reports.append(SingleIndexOverhead(
                index_name=idx_name,
                table_name=table_name,
                columns=cols,
                estimated_size_kb=index_kb,
                estimated_pages=total_pages,
                tree_depth=tree_depth,
                insert_penalty_percent=insert_penalty,
                command=cmd,
            ))

        total_index_kb = round(total_index_bytes / 1024, 1)
        ratio_percent = round((total_index_kb / max(table_size_kb, 0.1)) * 100, 1)

        # Cap overhead estimates at realistic bounds
        total_insert_penalty = min(85.0, round(total_insert_penalty, 1))
        total_update_penalty = min(60.0, round(total_update_penalty, 1))

        # Net ROI Efficiency: read speedup % / write penalty %
        roi_ratio = round(read_speedup_percent / max(total_insert_penalty, 1.0), 2)

        if roi_ratio >= 4.0:
            verdict = "EXCELLENT_ROI"
            badge = "EXCELLENT ROI (High Read Gain, Low Write Cost)"
        elif roi_ratio >= 1.5:
            verdict = "BALANCED_TRADE_OFF"
            badge = "BALANCED (Justified for OLTP)"
        elif read_speedup_percent > 0:
            verdict = "HIGH_WRITE_OVERHEAD"
            badge = "WRITE INTENSIVE (Recommended for OLAP / Read-Heavy)"
        else:
            verdict = "UNECONOMIC"
            badge = "NEUTRAL / LOW BENEFIT"

        recs = []
        if total_insert_penalty > 30.0:
            recs.append("Cumulative index count introduces significant write overhead (>30%). Consolidate redundant indexes.")
        if ratio_percent > 80.0:
            recs.append("Index footprint exceeds 80% of primary table size. Consider composite covering indexes instead of multiple single-column indexes.")
        if roi_ratio >= 3.0:
            recs.append(f"Net speedup of {read_speedup_percent}% vastly outstrips the ~{total_insert_penalty}% insert maintenance cost.")

        return IndexOverheadReport(
            total_index_size_kb=total_index_kb,
            table_size_kb=table_size_kb,
            index_to_table_ratio_percent=ratio_percent,
            estimated_insert_overhead_percent=total_insert_penalty,
            estimated_update_overhead_percent=total_update_penalty,
            roi_efficiency_ratio=roi_ratio,
            deployment_verdict=verdict,
            verdict_badge=badge,
            indexes=single_reports,
            recommendations=recs or ["Index write footprint is within healthy production parameters."],
        )

