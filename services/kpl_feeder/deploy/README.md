# kpl feeder

`stock-chaos-api` owns the Kaipanla protocol and decryption library; this directory owns the tickd business adapter and source switcher. Install the pinned dependencies from `services/kpl_feeder/requirements.txt` in `/home/exedev/services/kpl-feeder/venv`. Generate Python protobuf bindings with `bash native/tickd/make.sh --gen-py` after schema changes. Configure `TD_CONFIG` for the feeder process in `/home/exedev/tickdwork/kpl-feeder.env`; do not put credentials in this repository. The seed helper reads `stock_static` and `core_data.daily_kline_v1` in a short-lived subprocess using the feeder interpreter.

The input `a` and `v` are cumulative turnover and lots; tickd derives instantaneous `iv`, `ia`, and `ln`. Missing order book levels are zero and coverage is declared in source capability metadata.

Release from a committed checkout with `services/kpl_feeder/deploy/release.sh`. The release script smoke-checks the staged release before switching `current`; a failed check removes the staged release and leaves `current` unchanged. Install the unit and environment templates through the normal operations process. Switch with `/home/exedev/services/kpl-feeder/current/tickd-switch.sh kpl [--seed-checkpoint PATH]`, `rabbitmq`, or `status`; `--force-midday` overrides the protected window for emergency use.

Daily 09:05 baseline refresh and 09:16 health checks are scheduled by guardiand, with no systemd timer or cron.

The declarative single-active-source configuration is `<CORE_DATA_ROOT>/market_feed.json`. The switcher manages it together with `source.env` and records source provenance. The same interface is available as `python -m engine_core.market_feed_switch {kpl|rabbitmq|status}`; use `--dry-run` to inspect a switch without changes and `--config` / `--work-dir` to select paths.
