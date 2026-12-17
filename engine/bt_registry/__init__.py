"""TSA BT registry -- backtest lineage + per-trade path (#163 WP-BT1).

``mt4_htm_parser``  MT4 report + TaskInfo -> trades / baskets / .set versions
``path_mfe_mae``    .hst bars -> MFE / MAE with an explicit precision label
``schema``          the five-table SQLite layout
``cli``             ingest / path / verify / export

Nothing here decides what a good strategy is: it records what a backtest did
and how precisely that could be measured.
"""
