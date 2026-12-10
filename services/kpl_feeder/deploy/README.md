# kpl feeder

`stock-chaos-api` owns the Kaipanla protocol and decryption library; this directory owns the tickd business adapter and source switcher. Install kaipanla_plate 0.8.0 in `/home/exedev/services/kpl-feeder/venv`. Configure `TD_CONFIG` for the feeder process in `/home/exedev/tickdwork/kpl-feeder.env`; do not put credentials in this repository. The seed helper reads `stock_static` and `core_data.daily_kline_v1` through the engine shared venv.

The input `a` and `v` are cumulative turnover and lots; tickd derives instantaneous `iv`, `ia`, and `ln`. Missing order book levels are zero and coverage is declared in source capability metadata.

Release from a committed checkout with `services/kpl_feeder/deploy/release.sh`. Install the unit and environment templates through the normal operations process. Switch with `/home/exedev/services/kpl-feeder/current/tickd-switch.sh kpl [--seed-checkpoint PATH]`, `rabbitmq`, or `status`; `--force-midday` overrides the protected window for emergency use.
