# Symbiotic resonance retrospective smoke, 2026-11-30

The isolated selector smoke used read-only TD queries and the supplied Kaipan historical cache. On 2026-11-18, both variants selected 600410 with leader 002685 and volume ratio 0.7302915. On 2026-11-20 the three reconstructed chip associations had leader 603030 auction return -9.829%; both variants selected zero. The check used an in-memory snapshot, no mail and no ledger, and did not exercise the live market-history blacklist. Script: `/home/exedev/validation/symbiotic-resonance-20261130/smoke.py`, SHA-256 `78a4a2bf73c8e9a1c3f0b8c3bd2af6699d85f0bb211bdd81f14ba14e8c12c32e`.

The cache records were fetched 2026-11-26, after the smoke dates. These are retrospective research inputs, not proof of historical availability. The runtime loader excludes cache observations with missing or later availability timestamps; it therefore cannot reproduce these historical selections from this cache as if the data were available at the time. No execution or live deployment is established. The smoke only reconstructs the given dates using mutable TD and cache inputs.

The requested pytest command passed 47 tests. Cache 2026-11-17 SHA-256 `15a965d3366ec4502af673f82c0714bd461a8cac6cf8a6e00c6597418bc7f22c`; 2026-11-19 SHA-256 `661713e7bb6d3f31785728dc71294026e2a47fd46e3d62311819c00ab0c9ddb8`. Other input dates and TD rows were not frozen.
