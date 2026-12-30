---
title: Changelog
description: Review Meraki Dashboard Exporter releases, including new collectors, metric changes, fixes, and dependency updates.
---

# Changelog

## [5.1.6](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.5...v5.1.6) (2026-12-30)


### Bug Fixes

* use public log imports and classify API errors consistently ([#1600](https://github.com/rknightion/meraki-dashboard-exporter/issues/1600)) ([137717a](https://github.com/rknightion/meraki-dashboard-exporter/commit/137717a15df84f4daf0130be513795b089c86f11))

## [5.1.5](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.4...v5.1.5) (2026-12-29)


### Performance Improvements

* reconstruct expiry labels from the metric key ([#1595](https://github.com/rknightion/meraki-dashboard-exporter/issues/1595)) ([5e37bd7](https://github.com/rknightion/meraki-dashboard-exporter/commit/5e37bd7414959be1e99ef8ba4711903c807e36e4))


### Code Refactoring

* share list parsing and collector health handling ([#1594](https://github.com/rknightion/meraki-dashboard-exporter/issues/1594)) ([b714f69](https://github.com/rknightion/meraki-dashboard-exporter/commit/b714f698cb3ec369f96a2a4b4b15153ed8d9a47d))


### Documentation

* link to the Meraki MT Sensors integration ([#1574](https://github.com/rknightion/meraki-dashboard-exporter/issues/1574)) ([2e68ae5](https://github.com/rknightion/meraki-dashboard-exporter/commit/2e68ae58abcfc2f4b70a4bc708806cbde7930139))
* repair the high availability section link ([#1576](https://github.com/rknightion/meraki-dashboard-exporter/issues/1576)) ([97a48a7](https://github.com/rknightion/meraki-dashboard-exporter/commit/97a48a7a515bbb2b0fcbb0f2f210b32f6778201a))

## [5.1.4](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.3...v5.1.4) (2026-12-27)


### Performance Improvements

* **devices:** pass perPage=1000 on MX HA and MG cellular fetches with page-aware cost ([#1566](https://github.com/rknightion/meraki-dashboard-exporter/issues/1566)) ([b4cdefe](https://github.com/rknightion/meraki-dashboard-exporter/commit/b4cdefe3d02ecf718c263bafaf25e4472b272918))


### Code Refactoring

* **organization:** add unavailable-endpoint helper and drop duplicate fallbacks ([#1563](https://github.com/rknightion/meraki-dashboard-exporter/issues/1563)) ([446b9ff](https://github.com/rknightion/meraki-dashboard-exporter/commit/446b9ffdc56284ff1ee164d182dad27919e0cf5a))

## [5.1.3](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.2...v5.1.3) (2026-12-27)


### Bug Fixes

* **ui:** fix theme toggle live announcements, control API guidance, and All Labels disclosures ([#1550](https://github.com/rknightion/meraki-dashboard-exporter/issues/1550)) ([d874eed](https://github.com/rknightion/meraki-dashboard-exporter/commit/d874eedd071b91bfe282fd9e8e39f84d2752a763))


### Code Refactoring

* **collectors:** remove dead org-wide specific metric wrappers ([#1549](https://github.com/rknightion/meraki-dashboard-exporter/issues/1549)) ([3ee4dff](https://github.com/rknightion/meraki-dashboard-exporter/commit/3ee4dfffad72c04cd790c28d45106f368c7b9053))


### Documentation

* refresh documentation for changes since v5.1.2 ([#1556](https://github.com/rknightion/meraki-dashboard-exporter/issues/1556)) ([eb880bf](https://github.com/rknightion/meraki-dashboard-exporter/commit/eb880bf909061e9f26b2209198094300d22ffebb))

## [5.1.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.1...v5.1.2) (2026-12-26)


### Performance Improvements

* limit status collection to the network summary ([#1541](https://github.com/rknightion/meraki-dashboard-exporter/issues/1541)) ([7225a27](https://github.com/rknightion/meraki-dashboard-exporter/commit/7225a27a3fbc8c28a005026ec1fed579493d0f71))

## [5.1.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.1.0...v5.1.1) (2026-12-25)


### Bug Fixes

* **ui:** add region role and heading name to overflowing table containers ([#1532](https://github.com/rknightion/meraki-dashboard-exporter/issues/1532)) ([a980bd5](https://github.com/rknightion/meraki-dashboard-exporter/commit/a980bd566d31d5430b1f2c535520792c8a2dbb14))


### Performance Improvements

* **device:** run org-wide device sub-collections with bounded concurrency ([#1533](https://github.com/rknightion/meraki-dashboard-exporter/issues/1533)) ([4b721c7](https://github.com/rknightion/meraki-dashboard-exporter/commit/4b721c7a9fbaf0d6bdf89b756d0d6506e4fdd3f0))


### Documentation

* refresh documentation for changes since v5.1.0 ([#1535](https://github.com/rknightion/meraki-dashboard-exporter/issues/1535)) ([7164a57](https://github.com/rknightion/meraki-dashboard-exporter/commit/7164a5704bea599758d5b6c87cb2b8d3c0001f0e))

## [5.1.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.0.3...v5.1.0) (2026-12-25)


### Features

* **helm:** add extraVolumes and extraVolumeMounts to chart ([#1508](https://github.com/rknightion/meraki-dashboard-exporter/issues/1508)) ([8d53da8](https://github.com/rknightion/meraki-dashboard-exporter/commit/8d53da8f1774eebee0e9690b2fe853ea77d17b68))
* **metrics:** negotiate OpenMetrics exemplars and gzip on /metrics ([#1503](https://github.com/rknightion/meraki-dashboard-exporter/issues/1503)) ([d561583](https://github.com/rknightion/meraki-dashboard-exporter/commit/d56158379ba7665e93deb4704827dc29321006c4))


### Bug Fixes

* **cardinality:** show pending state before first collection completes ([#1505](https://github.com/rknightion/meraki-dashboard-exporter/issues/1505)) ([240179e](https://github.com/rknightion/meraki-dashboard-exporter/commit/240179e07dd6390e0468adbef410417699daae7e))
* **ci:** disable groma automatic scanner updates to prevent lock flake ([#1501](https://github.com/rknightion/meraki-dashboard-exporter/issues/1501)) ([d5a0a36](https://github.com/rknightion/meraki-dashboard-exporter/commit/d5a0a367584b5e7af2a7162d41a311aba6507c83))
* **clients:** inherit ClientData from NetworkClient to retain all API fields ([#1504](https://github.com/rknightion/meraki-dashboard-exporter/issues/1504)) ([8de2696](https://github.com/rknightion/meraki-dashboard-exporter/commit/8de2696beb0bab64c70302abd5a7dac89f422fae))
* **metrics:** respect Accept quality values when negotiating OpenMetrics ([#1517](https://github.com/rknightion/meraki-dashboard-exporter/issues/1517)) ([b5efbbf](https://github.com/rknightion/meraki-dashboard-exporter/commit/b5efbbfad8a4e521357fd91b637b4deaddff398a))
* **status:** render network filter, webhook, and data-log diagnostics on /status ([#1522](https://github.com/rknightion/meraki-dashboard-exporter/issues/1522)) ([1212c82](https://github.com/rknightion/meraki-dashboard-exporter/commit/1212c825fc56d19d99fc67b58a2da0f440171cbc))
* **status:** show pending or running state for collectors before first completion ([#1519](https://github.com/rknightion/meraki-dashboard-exporter/issues/1519)) ([6880cb1](https://github.com/rknightion/meraki-dashboard-exporter/commit/6880cb1500aed0277b0112d7602c1a3bf45cfa1a))
* **ui:** add skip-to-main-content link to shared page layout ([#1524](https://github.com/rknightion/meraki-dashboard-exporter/issues/1524)) ([b446ec6](https://github.com/rknightion/meraki-dashboard-exporter/commit/b446ec62a830b05d8e7a03e74dad4333a27f2078))
* **ui:** announce table filter counts with role=status ([#1525](https://github.com/rknightion/meraki-dashboard-exporter/issues/1525)) ([d0b5dc5](https://github.com/rknightion/meraki-dashboard-exporter/commit/d0b5dc5a19357040e6bfd1cf41fb083c4ef4a469))
* **ui:** hide collapsed metric taglists on all-labels page ([#1523](https://github.com/rknightion/meraki-dashboard-exporter/issues/1523)) ([1c1365d](https://github.com/rknightion/meraki-dashboard-exporter/commit/1c1365d80b12aad9804c1b9a19ad0e67b692609d))
* **ui:** hide disabled clients links and clarify single-page client filter ([#1513](https://github.com/rknightion/meraki-dashboard-exporter/issues/1513)) ([e2ae42e](https://github.com/rknightion/meraki-dashboard-exporter/commit/e2ae42e1a24ea4c821f2aa0fa2dcb7e9a0019ed9))
* **ui:** preserve pagination button focus and announce page changes ([#1526](https://github.com/rknightion/meraki-dashboard-exporter/issues/1526)) ([3c554ff](https://github.com/rknightion/meraki-dashboard-exporter/commit/3c554ff0e63471df971e56c307f47ed5bec6564e))
* **ui:** render HTML 503 error page for busy status and cardinality pages ([#1521](https://github.com/rknightion/meraki-dashboard-exporter/issues/1521)) ([2ca91be](https://github.com/rknightion/meraki-dashboard-exporter/commit/2ca91be6520111ad6c8e5ad0347c9dd9bb321547))
* **ui:** return HTML 401 guidance and mark token-gated links for browsers ([#1518](https://github.com/rknightion/meraki-dashboard-exporter/issues/1518)) ([624733c](https://github.com/rknightion/meraki-dashboard-exporter/commit/624733c7a0eddcf39739ecd874b11fbcc621c947))
* **ui:** wrap sortable table headers in native buttons and reset page on sort clear ([#1529](https://github.com/rknightion/meraki-dashboard-exporter/issues/1529)) ([76baa3d](https://github.com/rknightion/meraki-dashboard-exporter/commit/76baa3db1bd4eda4bf2b632ac05c148cfd8d3c1d))
* **ui:** wrap table cell details and show client usage breakdown without hover ([#1530](https://github.com/rknightion/meraki-dashboard-exporter/issues/1530)) ([8426b78](https://github.com/rknightion/meraki-dashboard-exporter/commit/8426b784355cd17f76d239928efb26d5fded20db))


### Performance Improvements

* **mr:** collect wireless connection stats with bounded concurrency ([#1509](https://github.com/rknightion/meraki-dashboard-exporter/issues/1509)) ([6d08c0a](https://github.com/rknightion/meraki-dashboard-exporter/commit/6d08c0acdc14daf67082c1230be9e0a457dc7208))
* **organization:** run due organisation sub-collections with bounded concurrency ([#1510](https://github.com/rknightion/meraki-dashboard-exporter/issues/1510)) ([fb00ebd](https://github.com/rknightion/meraki-dashboard-exporter/commit/fb00ebd6b9a0b258a78316efcea36d0190e3a0ee))


### Code Refactoring

* **collectors:** replace legacy _set_metric_value helper with _set_metric ([#1514](https://github.com/rknightion/meraki-dashboard-exporter/issues/1514)) ([2f89418](https://github.com/rknightion/meraki-dashboard-exporter/commit/2f894186f270a19917398aaa8ec9b128e59dfb12))
* **constants:** remove unused enums, constants, and type aliases ([#1507](https://github.com/rknightion/meraki-dashboard-exporter/issues/1507)) ([238a3e7](https://github.com/rknightion/meraki-dashboard-exporter/commit/238a3e7f9dc8e2182da3a8fa4c094d1a967ca3fe))
* **core:** remove unused core helpers and empty span_metrics module ([#1502](https://github.com/rknightion/meraki-dashboard-exporter/issues/1502)) ([6eefad7](https://github.com/rknightion/meraki-dashboard-exporter/commit/6eefad736d7478c1b6b1c97b4c33641af5c84100))
* **network-health:** centralize sub-collector error handling in base class ([#1506](https://github.com/rknightion/meraki-dashboard-exporter/issues/1506)) ([0c840c7](https://github.com/rknightion/meraki-dashboard-exporter/commit/0c840c757713ed6517a534e04136b267ab0bf4df))


### Documentation

* brief LOOP.md on facade expect= validation ([#1498](https://github.com/rknightion/meraki-dashboard-exporter/issues/1498)) ([ae1ddd3](https://github.com/rknightion/meraki-dashboard-exporter/commit/ae1ddd3f90091da6802e9867ed3afec3cfd3b211))
* refresh documentation for changes since 4ee6c5777284 ([#1520](https://github.com/rknightion/meraki-dashboard-exporter/issues/1520)) ([d9c366b](https://github.com/rknightion/meraki-dashboard-exporter/commit/d9c366bdd3debfe53f6686c882ee815918bba183))
* refresh documentation for changes since d9c366bdd3de ([#1528](https://github.com/rknightion/meraki-dashboard-exporter/issues/1528)) ([9c38db8](https://github.com/rknightion/meraki-dashboard-exporter/commit/9c38db8e1c3725d5e7470060a5b9c64fe5d2e8d1))
* refresh documentation for changes since v5.0.3 ([#1512](https://github.com/rknightion/meraki-dashboard-exporter/issues/1512)) ([4ee6c57](https://github.com/rknightion/meraki-dashboard-exporter/commit/4ee6c57772840c7624ea8faa8d629e93915fe048))

## [5.0.3](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.0.2...v5.0.3) (2026-12-24)


### Documentation

* **alerts:** describe the configured rate-limit decrease ([#1497](https://github.com/rknightion/meraki-dashboard-exporter/issues/1497)) ([119db5e](https://github.com/rknightion/meraki-dashboard-exporter/commit/119db5ed95bd186886e77bbbe42585bdb8779058))
* refresh documentation for changes since 3884e4efbf39 ([#1495](https://github.com/rknightion/meraki-dashboard-exporter/issues/1495)) ([e8e68ca](https://github.com/rknightion/meraki-dashboard-exporter/commit/e8e68ca8acd507ee6ca6ea9045fa7f8d8eccb2ae))

## [5.0.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.0.1...v5.0.2) (2026-12-24)


### Bug Fixes

* **device:** budget per-switch port cost when org endpoint is disabled ([#1493](https://github.com/rknightion/meraki-dashboard-exporter/issues/1493)) ([c7ea86b](https://github.com/rknightion/meraki-dashboard-exporter/commit/c7ea86b96c5047bd0291a59df1bd68c7e4990f8a))
* **device:** propagate unexpected processing errors to fail the cycle ([#1488](https://github.com/rknightion/meraki-dashboard-exporter/issues/1488)) ([5fea1d0](https://github.com/rknightion/meraki-dashboard-exporter/commit/5fea1d0e8cc26f89641230e8bcc74013154543a9))
* **harness:** match shutdown lifecycle order to SDK close callback sequence ([#1489](https://github.com/rknightion/meraki-dashboard-exporter/issues/1489)) ([479e20d](https://github.com/rknightion/meraki-dashboard-exporter/commit/479e20d88c9a1b7836fdab22c273c616c8900848))
* **otel:** log snapshot failures without counting them as OTLP exports ([#1487](https://github.com/rknightion/meraki-dashboard-exporter/issues/1487)) ([abd2ca4](https://github.com/rknightion/meraki-dashboard-exporter/commit/abd2ca4c63f68f037144c53b996307a5e4ed6ef9))
* **scheduler:** mark empty client network and config scopes as not applicable ([#1491](https://github.com/rknightion/meraki-dashboard-exporter/issues/1491)) ([610816b](https://github.com/rknightion/meraki-dashboard-exporter/commit/610816b5e40076d3de9030f2f163e7438475bc91))
* **ui:** keep focused headers visible past sticky column ([#1393](https://github.com/rknightion/meraki-dashboard-exporter/issues/1393)) ([d2195d6](https://github.com/rknightion/meraki-dashboard-exporter/commit/d2195d64519147705ecd3a3197634f8dccff370d))


### Documentation

* refresh documentation for changes since v5.0.1 ([#1486](https://github.com/rknightion/meraki-dashboard-exporter/issues/1486)) ([3884e4e](https://github.com/rknightion/meraki-dashboard-exporter/commit/3884e4efbf39b00b6d551b0d5e4c4ccb6b92c330))
* **telemetry:** clarify scheduler skip, AIMD backoff, stale alert, and per-switch port usage descriptions ([#1492](https://github.com/rknightion/meraki-dashboard-exporter/issues/1492)) ([f6efe95](https://github.com/rknightion/meraki-dashboard-exporter/commit/f6efe9596fd2f4f54f0b4664e46baccb385e5efb))

## [5.0.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v5.0.0...v5.0.1) (2026-12-24)


### Bug Fixes

* **api:** count HTTP success before validating decoded errors ([#1481](https://github.com/rknightion/meraki-dashboard-exporter/issues/1481)) ([a9f6591](https://github.com/rknightion/meraki-dashboard-exporter/commit/a9f65915daa2fbe3b7bd01bf9eb28fef5e68fbfc))
* **api:** reject page errors before merging and count body throttles ([#1448](https://github.com/rknightion/meraki-dashboard-exporter/issues/1448)) ([9cf6b00](https://github.com/rknightion/meraki-dashboard-exporter/commit/9cf6b00a64ded6047f1739a62ea990c9bbe50755))
* **collectors:** respect an empty network selection ([#1432](https://github.com/rknightion/meraki-dashboard-exporter/issues/1432)) ([2d6f451](https://github.com/rknightion/meraki-dashboard-exporter/commit/2d6f4519f97cb5079227db4ea48b656fb1870029))
* **collectors:** share organisation dispatch and failure accounting ([#1434](https://github.com/rknightion/meraki-dashboard-exporter/issues/1434)) ([90e3d67](https://github.com/rknightion/meraki-dashboard-exporter/commit/90e3d676e1afa5574c877b99292208d60ceac5ba))
* **collectors:** share per-key pacing and retry unanswered MV analytics ([#1440](https://github.com/rknightion/meraki-dashboard-exporter/issues/1440)) ([5dee1f5](https://github.com/rknightion/meraki-dashboard-exporter/commit/5dee1f5e18eb07a1d0177c83eec3775e094763ee))
* **device:** keep switch timers through partial discovery ([#1478](https://github.com/rknightion/meraki-dashboard-exporter/issues/1478)) ([66cc0b6](https://github.com/rknightion/meraki-dashboard-exporter/commit/66cc0b656d3a422fe98810c260f077058dec9035))
* **device:** prune MX and MV pacing keys after complete discovery ([#1442](https://github.com/rknightion/meraki-dashboard-exporter/issues/1442)) ([5c580d7](https://github.com/rknightion/meraki-dashboard-exporter/commit/5c580d74aaedc8e14f742302db4f01ee38fb6add))
* **inventory:** refresh unrelated cache resources independently ([#1443](https://github.com/rknightion/meraki-dashboard-exporter/issues/1443)) ([1cd722e](https://github.com/rknightion/meraki-dashboard-exporter/commit/1cd722ef27e3cc05fe9543a6c903d65fe405def2))
* **mr:** report malformed SSID rule responses as failed fetches ([#1465](https://github.com/rknightion/meraki-dashboard-exporter/issues/1465)) ([1b747c5](https://github.com/rknightion/meraki-dashboard-exporter/commit/1b747c5332a6e218fd10f125d21a4b4f8a5f5dec))


### Code Refactoring

* **alerts:** validate alert lists in the API facade ([#1451](https://github.com/rknightion/meraki-dashboard-exporter/issues/1451)) ([fabf4fb](https://github.com/rknightion/meraki-dashboard-exporter/commit/fabf4fbca1075b66d577ec5a59f5ddeb13046370))
* **api:** leave throttle retries to the facade ([#1476](https://github.com/rknightion/meraki-dashboard-exporter/issues/1476)) ([95d4012](https://github.com/rknightion/meraki-dashboard-exporter/commit/95d401217fc872e3f43fdbce3a86bd64da974306))
* **api:** require a response shape for every SDK method ([#1475](https://github.com/rknightion/meraki-dashboard-exporter/issues/1475)) ([53ec5ca](https://github.com/rknightion/meraki-dashboard-exporter/commit/53ec5ca7912e4216309a8a4d2bd033b84378e2f1))
* **api:** validate bound SDK calls at the facade boundary ([#1444](https://github.com/rknightion/meraki-dashboard-exporter/issues/1444)) ([02e2b31](https://github.com/rknightion/meraki-dashboard-exporter/commit/02e2b314dba7ae195d97ad69337c87a8130fa754))
* **clients:** validate client lists through the API facade ([#1456](https://github.com/rknightion/meraki-dashboard-exporter/issues/1456)) ([2b4da80](https://github.com/rknightion/meraki-dashboard-exporter/commit/2b4da807a5929cfdc4cedc5ec123bbd473ca33fb))
* **collectors:** isolate config and device steps in one runner ([#1435](https://github.com/rknightion/meraki-dashboard-exporter/issues/1435)) ([1344280](https://github.com/rknightion/meraki-dashboard-exporter/commit/1344280d79ef43934851f27766c683a0a508635f))
* **collectors:** use one result for organisation steps ([#1436](https://github.com/rknightion/meraki-dashboard-exporter/issues/1436)) ([f618744](https://github.com/rknightion/meraki-dashboard-exporter/commit/f6187443a1a0939dd408452374c9e69c6aea98b8))
* **collectors:** use step outcomes for group completion ([#1439](https://github.com/rknightion/meraki-dashboard-exporter/issues/1439)) ([879f4a9](https://github.com/rknightion/meraki-dashboard-exporter/commit/879f4a9729d6003ee2e2790869730c3f072135cf))
* **config:** validate responses in the API facade ([#1452](https://github.com/rknightion/meraki-dashboard-exporter/issues/1452)) ([e0dd916](https://github.com/rknightion/meraki-dashboard-exporter/commit/e0dd916adec644d5f3183ce4a3cfab9be9b567db))
* **device:** validate memory history in the API facade ([#1459](https://github.com/rknightion/meraki-dashboard-exporter/issues/1459)) ([66651c1](https://github.com/rknightion/meraki-dashboard-exporter/commit/66651c174ba858222ecbf7c689e5983e6941f8b5))
* **discovery:** validate startup responses in the API facade ([#1449](https://github.com/rknightion/meraki-dashboard-exporter/issues/1449)) ([e5978b0](https://github.com/rknightion/meraki-dashboard-exporter/commit/e5978b09b6aba19c7421decdad37b32cb7938bbf))
* **docs:** share metric visitor scopes and settings loading ([#1480](https://github.com/rknightion/meraki-dashboard-exporter/issues/1480)) ([3133749](https://github.com/rknightion/meraki-dashboard-exporter/commit/3133749cb91f3451abcde440f4ef4179c9c7a311))
* **insight:** validate both list responses in the API facade ([#1457](https://github.com/rknightion/meraki-dashboard-exporter/issues/1457)) ([20289f0](https://github.com/rknightion/meraki-dashboard-exporter/commit/20289f0c62172f6808fe1bf3328759b51f0d525e))
* **inventory:** delegate bound SDK response checks to the facade ([#1450](https://github.com/rknightion/meraki-dashboard-exporter/issues/1450)) ([8ba2362](https://github.com/rknightion/meraki-dashboard-exporter/commit/8ba236239e08cfb9eb4818f9670364d6bdf04451))
* **mg:** validate cellular responses in the API facade ([#1460](https://github.com/rknightion/meraki-dashboard-exporter/issues/1460)) ([a32546f](https://github.com/rknightion/meraki-dashboard-exporter/commit/a32546f52a0b729e497791fbb39d429094a45b38))
* **ms:** validate switch responses through the API facade ([#1463](https://github.com/rknightion/meraki-dashboard-exporter/issues/1463)) ([5982bd7](https://github.com/rknightion/meraki-dashboard-exporter/commit/5982bd7d86eda357b2bfc89b355527c86f75733a))
* **mt:** validate sensor alert responses in the API facade ([#1458](https://github.com/rknightion/meraki-dashboard-exporter/issues/1458)) ([2af619a](https://github.com/rknightion/meraki-dashboard-exporter/commit/2af619a323e6accf94f2a39e1b53363c1dc5854e))
* **mt:** validate sensor responses through the API facade ([#1461](https://github.com/rknightion/meraki-dashboard-exporter/issues/1461)) ([7beafb5](https://github.com/rknightion/meraki-dashboard-exporter/commit/7beafb547701cb898927bc509b9d97b71cf22521))
* **mv:** validate camera responses in the API facade ([#1462](https://github.com/rknightion/meraki-dashboard-exporter/issues/1462)) ([534e95b](https://github.com/rknightion/meraki-dashboard-exporter/commit/534e95b5c515c9b36aa7cb28e548ca70c6d75d3d))
* **mx:** validate appliance responses in the API facade ([#1464](https://github.com/rknightion/meraki-dashboard-exporter/issues/1464)) ([c4fa840](https://github.com/rknightion/meraki-dashboard-exporter/commit/c4fa840c866ccdd0b56d69694c39c5d2d51e6fe2))
* **network:** validate network health responses in the facade ([#1466](https://github.com/rknightion/meraki-dashboard-exporter/issues/1466)) ([d72386a](https://github.com/rknightion/meraki-dashboard-exporter/commit/d72386a8feff5d8c0d589060318db2bb3a1a6926))
* validate organisation responses in the API facade ([#1467](https://github.com/rknightion/meraki-dashboard-exporter/issues/1467)) ([e793c8d](https://github.com/rknightion/meraki-dashboard-exporter/commit/e793c8dcb7f67a1eda78db8e1e0285d10611e875))


### Documentation

* refresh documentation for changes since 2d6f4519f97c ([#1438](https://github.com/rknightion/meraki-dashboard-exporter/issues/1438)) ([e5d54e9](https://github.com/rknightion/meraki-dashboard-exporter/commit/e5d54e935cba455794f24b271e54883bac8601b2))
* refresh documentation for changes since a5ee3dc75a7d ([#1447](https://github.com/rknightion/meraki-dashboard-exporter/issues/1447)) ([ca971df](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca971dfd096b259abcaefe121dbbe7c26d764ccb))
* refresh documentation for changes since ca971dfd096b ([#1455](https://github.com/rknightion/meraki-dashboard-exporter/issues/1455)) ([5e371d9](https://github.com/rknightion/meraki-dashboard-exporter/commit/5e371d9de197e04d163e1cdbb5e784ad6f4c78bb))
* refresh documentation for changes since e5d54e935cba ([#1441](https://github.com/rknightion/meraki-dashboard-exporter/issues/1441)) ([a5ee3dc](https://github.com/rknightion/meraki-dashboard-exporter/commit/a5ee3dc75a7dc72d21204821c55b49a69292e9f7))

## [5.0.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v4.1.2...v5.0.0) (2026-12-23)


### ⚠ BREAKING CHANGES

* use the shared exporter names for collector and OTLP delivery metrics ([#1406](https://github.com/rknightion/meraki-dashboard-exporter/issues/1406))

### Features

* use the shared exporter names for collector and OTLP delivery metrics ([#1406](https://github.com/rknightion/meraki-dashboard-exporter/issues/1406)) ([9415c07](https://github.com/rknightion/meraki-dashboard-exporter/commit/9415c07bf78641432dab0dee9550cedb9bed669f))


### Bug Fixes

* **collectors:** correct small faults the behaviour tests found ([#1430](https://github.com/rknightion/meraki-dashboard-exporter/issues/1430)) ([badc7fd](https://github.com/rknightion/meraki-dashboard-exporter/commit/badc7fd7b6f76a72340850e1890e16519b1ff132))
* **collectors:** count each Meraki request once and analyse cardinality off the event loop ([#1422](https://github.com/rknightion/meraki-dashboard-exporter/issues/1422)) ([4c567fc](https://github.com/rknightion/meraki-dashboard-exporter/commit/4c567fc9d6be3d070c81217c8a1f9c9c9b518675))
* **collectors:** report failed Meraki requests instead of zeros and stale values ([#1401](https://github.com/rknightion/meraki-dashboard-exporter/issues/1401)) ([f202f37](https://github.com/rknightion/meraki-dashboard-exporter/commit/f202f37ff212aee7668d698451ffa2f637433e4f))
* **dashboards:** show names in legends and keep joins working across an upgrade ([#1421](https://github.com/rknightion/meraki-dashboard-exporter/issues/1421)) ([abac7df](https://github.com/rknightion/meraki-dashboard-exporter/commit/abac7df90f1090f885b5a1787ec9e94c055432a4))
* **image:** patch BusyBox and SQLite and rerun the package upgrade per commit ([#1387](https://github.com/rknightion/meraki-dashboard-exporter/issues/1387)) ([13af690](https://github.com/rknightion/meraki-dashboard-exporter/commit/13af6906e5ad2c76f4b031ba2467b6c2eac57d8d))
* **ms:** read switch port usage from one place and on one clock ([#1405](https://github.com/rknightion/meraki-dashboard-exporter/issues/1405)) ([f1f56fd](https://github.com/rknightion/meraki-dashboard-exporter/commit/f1f56fddf749e4f8e4ba8e62597b418f9831b900))
* **scheduler:** keep one record for each endpoint-group attempt ([#1399](https://github.com/rknightion/meraki-dashboard-exporter/issues/1399)) ([95f6bf4](https://github.com/rknightion/meraki-dashboard-exporter/commit/95f6bf413f78dd3415330f71de798be2a1e8fe67))


### Code Refactoring

* **collectors:** make the inventory a required part of a collector ([#1414](https://github.com/rknightion/meraki-dashboard-exporter/issues/1414)) ([8e78b22](https://github.com/rknightion/meraki-dashboard-exporter/commit/8e78b220de276e78982e5ef45d91b5de9facb097))
* delete code that only tests call ([#1395](https://github.com/rknightion/meraki-dashboard-exporter/issues/1395)) ([c4b9892](https://github.com/rknightion/meraki-dashboard-exporter/commit/c4b9892f48b24d1d56ac4055dab6adc38ffa6fb7))
* **telemetry:** generate the Meraki metric names from the registry ([#1424](https://github.com/rknightion/meraki-dashboard-exporter/issues/1424)) ([2705a90](https://github.com/rknightion/meraki-dashboard-exporter/commit/2705a9018e8a94c10d531ec071b8ea2b61ca3e9a))


### Documentation

* give every page a kind and reader and run the docs check ([#1420](https://github.com/rknightion/meraki-dashboard-exporter/issues/1420)) ([cf98efe](https://github.com/rknightion/meraki-dashboard-exporter/commit/cf98efec5b944bdd352f092d5eb902f8380311bf))
* refresh documentation for changes since 6760c8edc701 ([#1398](https://github.com/rknightion/meraki-dashboard-exporter/issues/1398)) ([ec7ee6d](https://github.com/rknightion/meraki-dashboard-exporter/commit/ec7ee6d4782043fa7d1e4492d0999faeb55ee21d))
* refresh documentation for changes since 72077175ee9f ([#1426](https://github.com/rknightion/meraki-dashboard-exporter/issues/1426)) ([0aff543](https://github.com/rknightion/meraki-dashboard-exporter/commit/0aff5430d26ffecf400ef375144a87f3cfc2f31a))
* refresh documentation for changes since 9a10489bf45c ([#1413](https://github.com/rknightion/meraki-dashboard-exporter/issues/1413)) ([c3c0512](https://github.com/rknightion/meraki-dashboard-exporter/commit/c3c0512df5d8578108e9072aa1d17c26b8ee93bb))
* refresh documentation for changes since c3c0512df5d8 ([#1419](https://github.com/rknightion/meraki-dashboard-exporter/issues/1419)) ([7207717](https://github.com/rknightion/meraki-dashboard-exporter/commit/72077175ee9fe507f80994debe4d8d34888ab479))
* refresh documentation for changes since db74ab0ec763 ([#1409](https://github.com/rknightion/meraki-dashboard-exporter/issues/1409)) ([9a10489](https://github.com/rknightion/meraki-dashboard-exporter/commit/9a10489bf45cba3a1cd53c337f7b92eab3c4ec6a))
* refresh documentation for changes since ec7ee6d47820 ([#1404](https://github.com/rknightion/meraki-dashboard-exporter/issues/1404)) ([db74ab0](https://github.com/rknightion/meraki-dashboard-exporter/commit/db74ab0ec763fd322231e13810afa45fbfac785f))
* refresh documentation for changes since v4.1.2 ([#1391](https://github.com/rknightion/meraki-dashboard-exporter/issues/1391)) ([6760c8e](https://github.com/rknightion/meraki-dashboard-exporter/commit/6760c8edc701d4ce52670a5898d4f19cfad890d7))

## [4.1.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v4.1.1...v4.1.2) (2026-12-22)


### Bug Fixes

* **app:** render HTML error pages with base template ([#1369](https://github.com/rknightion/meraki-dashboard-exporter/issues/1369)) ([8a40885](https://github.com/rknightion/meraki-dashboard-exporter/commit/8a408850356aa3675c6b31529e9495c2f0ae705d))


### Documentation

* **agents:** describe mesh status-first error classification ([#1296](https://github.com/rknightion/meraki-dashboard-exporter/issues/1296)) ([047ba75](https://github.com/rknightion/meraki-dashboard-exporter/commit/047ba75e4f1cf03687d633378acb8f8377ea7fe3))
* keep project-specific checks and remove repeated instructions ([#1306](https://github.com/rknightion/meraki-dashboard-exporter/issues/1306)) ([68bd2b9](https://github.com/rknightion/meraki-dashboard-exporter/commit/68bd2b9ba38b392b320fffb0cf43473253a646b7))
* optimise README and visuals for GitHub discoverability ([#1337](https://github.com/rknightion/meraki-dashboard-exporter/issues/1337)) ([8c9ee96](https://github.com/rknightion/meraki-dashboard-exporter/commit/8c9ee9627079e7a100446e64242d3a0c37a9347c))

## [4.1.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v4.1.0...v4.1.1) (2026-12-14)


### Bug Fixes

* **mesh:** classify HTTP status before caching 404 no-repeaters ([#1295](https://github.com/rknightion/meraki-dashboard-exporter/issues/1295)) ([c5284b4](https://github.com/rknightion/meraki-dashboard-exporter/commit/c5284b49845e624e113f3ee7cbf178ddba02ca8d))


### Documentation

* keep diagram labels readable in dark mode ([#1294](https://github.com/rknightion/meraki-dashboard-exporter/issues/1294)) ([60e2c51](https://github.com/rknightion/meraki-dashboard-exporter/commit/60e2c51e18e096097346ca5f75c193461634839e))
* keep error page navigation inside the exporter guide ([#1292](https://github.com/rknightion/meraki-dashboard-exporter/issues/1292)) ([7cf432f](https://github.com/rknightion/meraki-dashboard-exporter/commit/7cf432ff829ae5b80704a1743856389e9a42406a))

## [4.1.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v4.0.1...v4.1.0) (2026-12-13)


### Features

* **ui:** apply Orbit to the exporter dashboard and status views ([#1290](https://github.com/rknightion/meraki-dashboard-exporter/issues/1290)) ([96fe330](https://github.com/rknightion/meraki-dashboard-exporter/commit/96fe3306bfeba511999292858ae21d3fc0a4f8e5))


### Bug Fixes

* **mesh:** recheck a network without repeaters once a day ([#1256](https://github.com/rknightion/meraki-dashboard-exporter/issues/1256)) ([d3cd3bc](https://github.com/rknightion/meraki-dashboard-exporter/commit/d3cd3bc2cbed8bde09153f7ec35c61d8e055910e))
* **mx:** skip malware requests on passthrough vMX networks ([#1280](https://github.com/rknightion/meraki-dashboard-exporter/issues/1280)) ([1472f5b](https://github.com/rknightion/meraki-dashboard-exporter/commit/1472f5b11a91e86dd773334e12d0566fc4d6cbee))


### Documentation

* refresh documentation for changes since v4.0.1 ([#1283](https://github.com/rknightion/meraki-dashboard-exporter/issues/1283)) ([7f60f52](https://github.com/rknightion/meraki-dashboard-exporter/commit/7f60f5232c946257be434a7f45746a1c73df1e38))

## [4.0.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v4.0.0...v4.0.1) (2026-12-09)


### Bug Fixes

* **image:** require patched Alpine runtime packages ([#1203](https://github.com/rknightion/meraki-dashboard-exporter/issues/1203)) ([9df2207](https://github.com/rknightion/meraki-dashboard-exporter/commit/9df220754e5d66c205501fae978f80a8a605541e))
* **mx:** spread the per-network config fan-out across its interval ([#1258](https://github.com/rknightion/meraki-dashboard-exporter/issues/1258)) ([7f52421](https://github.com/rknightion/meraki-dashboard-exporter/commit/7f52421f1a165f3ba673074e7c4489b8f7e8778d))
* **scheduler:** stop self-paced groups the profile excludes ([#1257](https://github.com/rknightion/meraki-dashboard-exporter/issues/1257)) ([29f8943](https://github.com/rknightion/meraki-dashboard-exporter/commit/29f89430fd691fff85ba0a452e52d8943e73f30f))


### Documentation

* remove extra.js that broke mermaid diagrams ([#1238](https://github.com/rknightion/meraki-dashboard-exporter/issues/1238)) ([7df162d](https://github.com/rknightion/meraki-dashboard-exporter/commit/7df162d7178da6c6d53b606561c7aa7ff37f539e))

## [4.0.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v3.0.0...v4.0.0) (2026-11-26)


### ⚠ BREAKING CHANGES

* slim the runtime image and improve collector correctness

### Features

* add dashboard scrape selection and retire scan exceptions ([7d94d04](https://github.com/rknightion/meraki-dashboard-exporter/commit/7d94d047c9fa4b5ce2005977e5c168965e8cb3e5)), closes [#959](https://github.com/rknightion/meraki-dashboard-exporter/issues/959) [#957](https://github.com/rknightion/meraki-dashboard-exporter/issues/957) [#1019](https://github.com/rknightion/meraki-dashboard-exporter/issues/1019) [#876](https://github.com/rknightion/meraki-dashboard-exporter/issues/876)
* add MT reading timestamps and fix seven collector, scheduler and API-facade bugs ([#1091](https://github.com/rknightion/meraki-dashboard-exporter/issues/1091)) ([edbd4c6](https://github.com/rknightion/meraki-dashboard-exporter/commit/edbd4c6cba8dedb961088ef4a1eb8446bfe9a8c5)), closes [#974](https://github.com/rknightion/meraki-dashboard-exporter/issues/974) [#970](https://github.com/rknightion/meraki-dashboard-exporter/issues/970) [#978](https://github.com/rknightion/meraki-dashboard-exporter/issues/978) [#990](https://github.com/rknightion/meraki-dashboard-exporter/issues/990) [#999](https://github.com/rknightion/meraki-dashboard-exporter/issues/999) [#993](https://github.com/rknightion/meraki-dashboard-exporter/issues/993) [#994](https://github.com/rknightion/meraki-dashboard-exporter/issues/994) [#1009](https://github.com/rknightion/meraki-dashboard-exporter/issues/1009)
* **mr:** resume oversized signal-quality fan-outs where they stopped ([#1092](https://github.com/rknightion/meraki-dashboard-exporter/issues/1092)) ([c70c871](https://github.com/rknightion/meraki-dashboard-exporter/commit/c70c871a7abfbabe4c7da908900a9dddf175bf85)), closes [#996](https://github.com/rknightion/meraki-dashboard-exporter/issues/996)
* slim the runtime image and improve collector correctness ([2bf6047](https://github.com/rknightion/meraki-dashboard-exporter/commit/2bf60472896897537f0196b5e62e29b9eab5bfea)), closes [#960](https://github.com/rknightion/meraki-dashboard-exporter/issues/960) [#1100](https://github.com/rknightion/meraki-dashboard-exporter/issues/1100) [#1101](https://github.com/rknightion/meraki-dashboard-exporter/issues/1101) [#1010](https://github.com/rknightion/meraki-dashboard-exporter/issues/1010) [#1046](https://github.com/rknightion/meraki-dashboard-exporter/issues/1046) [#1099](https://github.com/rknightion/meraki-dashboard-exporter/issues/1099) [#1001](https://github.com/rknightion/meraki-dashboard-exporter/issues/1001) [#1002](https://github.com/rknightion/meraki-dashboard-exporter/issues/1002)


### Bug Fixes

* **alerts:** align static rules with chart ([cc81a17](https://github.com/rknightion/meraki-dashboard-exporter/commit/cc81a17a924c18e15e7eab86baab521a8ecbea8e)), closes [#1015](https://github.com/rknightion/meraki-dashboard-exporter/issues/1015)
* **alerts:** scope device down alerts by status and source ([98eb0ee](https://github.com/rknightion/meraki-dashboard-exporter/commit/98eb0ee2fb816ab48a90449ea78a9da502e29746)), closes [#1014](https://github.com/rknightion/meraki-dashboard-exporter/issues/1014)
* **batch:** bound batch fan-outs by api.concurrency_limit ([#1090](https://github.com/rknightion/meraki-dashboard-exporter/issues/1090)) ([92b4a2f](https://github.com/rknightion/meraki-dashboard-exporter/commit/92b4a2f2286705e879c35f6d66aca17323044656)), closes [#1000](https://github.com/rknightion/meraki-dashboard-exporter/issues/1000)
* **build:** make just setup use the pinned python ([#1140](https://github.com/rknightion/meraki-dashboard-exporter/issues/1140)) ([26fd36e](https://github.com/rknightion/meraki-dashboard-exporter/commit/26fd36e442d22458d2e54d1f3cccc6481fcfe763))
* **ci:** flag releases whose publish failed ([#1132](https://github.com/rknightion/meraki-dashboard-exporter/issues/1132)) ([9091ef1](https://github.com/rknightion/meraki-dashboard-exporter/commit/9091ef10c7983f29030a27bd7b3cd97636a30c4f))
* **ci:** stamp tagged images with their version and commit ([#1131](https://github.com/rknightion/meraki-dashboard-exporter/issues/1131)) ([ee318c0](https://github.com/rknightion/meraki-dashboard-exporter/commit/ee318c07d7368c1ff4dbb030e4e5fcac056b08ad))
* correct eight collector, scheduler, inventory and webhook bugs ([#1085](https://github.com/rknightion/meraki-dashboard-exporter/issues/1085)) ([20536c8](https://github.com/rknightion/meraki-dashboard-exporter/commit/20536c804c2ffc33a251f59acdd0c94c122c3c78)), closes [#973](https://github.com/rknightion/meraki-dashboard-exporter/issues/973) [#971](https://github.com/rknightion/meraki-dashboard-exporter/issues/971) [#1005](https://github.com/rknightion/meraki-dashboard-exporter/issues/1005) [#976](https://github.com/rknightion/meraki-dashboard-exporter/issues/976) [#988](https://github.com/rknightion/meraki-dashboard-exporter/issues/988) [#1004](https://github.com/rknightion/meraki-dashboard-exporter/issues/1004) [#980](https://github.com/rknightion/meraki-dashboard-exporter/issues/980) [#992](https://github.com/rknightion/meraki-dashboard-exporter/issues/992)
* correct four device, MR data-log and org count bugs ([#1093](https://github.com/rknightion/meraki-dashboard-exporter/issues/1093)) ([3579a96](https://github.com/rknightion/meraki-dashboard-exporter/commit/3579a96b5dcee3bc9bc884e66b505f58b3c57466)), closes [#975](https://github.com/rknightion/meraki-dashboard-exporter/issues/975) [#989](https://github.com/rknightion/meraki-dashboard-exporter/issues/989) [#981](https://github.com/rknightion/meraki-dashboard-exporter/issues/981) [#991](https://github.com/rknightion/meraki-dashboard-exporter/issues/991)
* **device:** expire superseded device status info and MS port info series on rename ([#1097](https://github.com/rknightion/meraki-dashboard-exporter/issues/1097)) ([5b4f3da](https://github.com/rknightion/meraki-dashboard-exporter/commit/5b4f3da9e74388dccacd1fec64ca882fedd62b23)), closes [#998](https://github.com/rknightion/meraki-dashboard-exporter/issues/998)
* keep the cached org name on a failed refresh and prune the MR packet cache ([#1095](https://github.com/rknightion/meraki-dashboard-exporter/issues/1095)) ([2c227c9](https://github.com/rknightion/meraki-dashboard-exporter/commit/2c227c9263edf12e000dbf7fd060ed962e3b4bda)), closes [#1006](https://github.com/rknightion/meraki-dashboard-exporter/issues/1006) [#979](https://github.com/rknightion/meraki-dashboard-exporter/issues/979)
* **mr:** keep refreshing firewall l3 rules while l7 fails ([#1135](https://github.com/rknightion/meraki-dashboard-exporter/issues/1135)) ([0f7f2cb](https://github.com/rknightion/meraki-dashboard-exporter/commit/0f7f2cb572693e8ee36660402b87624492a3a26c))
* **ms:** fall back to per-switch port collection only when the org endpoint is absent ([#1096](https://github.com/rknightion/meraki-dashboard-exporter/issues/1096)) ([4f6f363](https://github.com/rknightion/meraki-dashboard-exporter/commit/4f6f36364c707dbb824d24a8aa375ab5acfd1891)), closes [#997](https://github.com/rknightion/meraki-dashboard-exporter/issues/997)
* **mx:** skip VLAN and static-route calls on passthrough appliances ([#1137](https://github.com/rknightion/meraki-dashboard-exporter/issues/1137)) ([62fede7](https://github.com/rknightion/meraki-dashboard-exporter/commit/62fede7ea98f5c5761436377e766ad4757da29f3))
* restore meraki tracing and check api model coverage ([9bddf67](https://github.com/rknightion/meraki-dashboard-exporter/commit/9bddf6777a6f878f36a7d95324619673aab9b45b)), closes [#1011](https://github.com/rknightion/meraki-dashboard-exporter/issues/1011) [#982](https://github.com/rknightion/meraki-dashboard-exporter/issues/982) [#961](https://github.com/rknightion/meraki-dashboard-exporter/issues/961) [#1024](https://github.com/rknightion/meraki-dashboard-exporter/issues/1024)
* resume ssid firewall collection across cycles ([#1113](https://github.com/rknightion/meraki-dashboard-exporter/issues/1113)) ([b825a8c](https://github.com/rknightion/meraki-dashboard-exporter/commit/b825a8cede67776b129472dd3040f3f6722017d3))


### Dependencies

* move the runtime and toolchain to python 3.15 ([#1141](https://github.com/rknightion/meraki-dashboard-exporter/issues/1141)) ([8e9f6af](https://github.com/rknightion/meraki-dashboard-exporter/commit/8e9f6af1e7149024afd72b2943070961ae574d67))

## [3.0.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.3.1...v3.0.0) (2026-11-20)


### ⚠ BREAKING CHANGES

* correct collection, configuration, dashboards and CI ([#1037](https://github.com/rknightion/meraki-dashboard-exporter/issues/1037))

### Features

* **mx:** export VPN peer loss, jitter and MOS from vpn stats ([#1045](https://github.com/rknightion/meraki-dashboard-exporter/issues/1045)) ([f55d7f1](https://github.com/rknightion/meraki-dashboard-exporter/commit/f55d7f10d05a566ba8a5fa214ed613761719ba58))


### Bug Fixes

* correct collection, configuration, dashboards and CI ([#1037](https://github.com/rknightion/meraki-dashboard-exporter/issues/1037)) ([535b9af](https://github.com/rknightion/meraki-dashboard-exporter/commit/535b9afd89d1b6fe5d37a6ddb52cbeb9038ad54a))
* **mx:** skip warm spares for the appliance performance score ([#1044](https://github.com/rknightion/meraki-dashboard-exporter/issues/1044)) ([76908c6](https://github.com/rknightion/meraki-dashboard-exporter/commit/76908c6128bd991df2ebe47933631e12e1fb7351))
* **mx:** throttle failed VLAN and static-route requests ([#1059](https://github.com/rknightion/meraki-dashboard-exporter/issues/1059)) ([cce37c5](https://github.com/rknightion/meraki-dashboard-exporter/commit/cce37c57047ec704a22dfd9437e7555b80085459))

## [2.3.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.3.0...v2.3.1) (2026-11-11)


### Bug Fixes

* harden logging, webhook input, token checks and config views ([#1029](https://github.com/rknightion/meraki-dashboard-exporter/issues/1029)) ([0ea396c](https://github.com/rknightion/meraki-dashboard-exporter/commit/0ea396c9b9d82170173ba280c86868f489ac6766))
* mask URL credentials by setting, and keep rejected values out of errors ([#1035](https://github.com/rknightion/meraki-dashboard-exporter/issues/1035)) ([5fdc843](https://github.com/rknightion/meraki-dashboard-exporter/commit/5fdc843d6d916717c6509ccc8745f959678ec45f))
* MX empty-response gates, AIMD floor and inventory lock re-entry ([#955](https://github.com/rknightion/meraki-dashboard-exporter/issues/955)) ([c3c134f](https://github.com/rknightion/meraki-dashboard-exporter/commit/c3c134f70273ee7aefc00c3055728f1db0d77bd3))
* read Meraki usage units as the dashboard does ([#1033](https://github.com/rknightion/meraki-dashboard-exporter/issues/1033)) ([7b3e218](https://github.com/rknightion/meraki-dashboard-exporter/commit/7b3e2182a1795198431501c5d079585d8c536e7c))
* **renovate:** use managerFilePatterns for the justfile regex managers ([82dd722](https://github.com/rknightion/meraki-dashboard-exporter/commit/82dd7222e6733f9ab0115716b14038b5e309a863))


### Documentation

* replace real identifiers with placeholders ([#1028](https://github.com/rknightion/meraki-dashboard-exporter/issues/1028)) ([0700637](https://github.com/rknightion/meraki-dashboard-exporter/commit/07006374322839afc8d845182c78853ad13a931a))
* state the Apache-2.0 licence in the README ([#1027](https://github.com/rknightion/meraki-dashboard-exporter/issues/1027)) ([0cd22d7](https://github.com/rknightion/meraki-dashboard-exporter/commit/0cd22d7fa8109ec26fc9e75a26ed9ec5672d509b))

## [2.3.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.2.3...v2.3.0) (2026-10-28)


### Features

* **mx:** per-network security events by IPS outcome and priority ([#859](https://github.com/rknightion/meraki-dashboard-exporter/issues/859)) ([00eb2fc](https://github.com/rknightion/meraki-dashboard-exporter/commit/00eb2fcaa74fd82e98d1062f06754b7d6d6948b1))


### Bug Fixes

* **mx:** keep security-event metrics when a row or the inventory is malformed ([0174246](https://github.com/rknightion/meraki-dashboard-exporter/commit/01742465d18a0b29483192d2f032ca818aff14c0))

## [2.2.3](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.2.2...v2.2.3) (2026-10-21)


### Bug Fixes

* **deps:** refresh locks and remove vulnerable runtime trust stores ([#796](https://github.com/rknightion/meraki-dashboard-exporter/issues/796)) ([6b4e847](https://github.com/rknightion/meraki-dashboard-exporter/commit/6b4e847a4c995480d6988c98abd051418ca3c268))
* **deps:** update dependency meraki to v4.6.0 ([#810](https://github.com/rknightion/meraki-dashboard-exporter/issues/810)) ([706bc12](https://github.com/rknightion/meraki-dashboard-exporter/commit/706bc12ea6642f0f75d096dd282f7d625305d949))
* **deps:** update dependency meraki to v4.7.0 ([#823](https://github.com/rknightion/meraki-dashboard-exporter/issues/823)) ([bfb72dd](https://github.com/rknightion/meraki-dashboard-exporter/commit/bfb72dd419d8a05791ac3d62cdf30ceb453fb690))


### Documentation

* **agents:** drop stale history, cached facts and restated global rules ([a3ee58d](https://github.com/rknightion/meraki-dashboard-exporter/commit/a3ee58d14a7835bf50c2ddb6cc421f917e09d161))
* **agents:** drop testing rule now owned by the global policy ([e0bfd15](https://github.com/rknightion/meraki-dashboard-exporter/commit/e0bfd15a81966af6dd4df591f2021dc1ea51a891))
* **loop:** adopt the lean LOOP.md and point at the loop contract ([9920b01](https://github.com/rknightion/meraki-dashboard-exporter/commit/9920b01536800a7f68f6555388cdf71d660a910a))
* name the Task interface section ([f8087c9](https://github.com/rknightion/meraki-dashboard-exporter/commit/f8087c9ffd62a181f19b3b13b32d5fb5b83e1ae9))
* publish canonical agent documents ([bd6cfbb](https://github.com/rknightion/meraki-dashboard-exporter/commit/bd6cfbb9857b2380e6f9ca6dc58e23d1e12bce47))
* publish canonical agent documents ([a5f7f34](https://github.com/rknightion/meraki-dashboard-exporter/commit/a5f7f34c7bc5a9eeb066d4a85a02f3ea584b723f))
* publish canonical agent documents ([7141fd5](https://github.com/rknightion/meraki-dashboard-exporter/commit/7141fd51e9d0b312df2e685c7d5a92aa54ba9118))
* publish canonical agent documents ([28fc5a3](https://github.com/rknightion/meraki-dashboard-exporter/commit/28fc5a39f3b475b8c791b8853f6fcc4ac54404fb))
* publish canonical agent documents ([0e9b791](https://github.com/rknightion/meraki-dashboard-exporter/commit/0e9b791d7fc053e32387c3af2c3fa35b3f1bfd15))
* publish canonical agent documents ([57040bc](https://github.com/rknightion/meraki-dashboard-exporter/commit/57040bc8136729458767cc87ba1f80a54b144fd9))
* publish canonical agent documents ([aaa0050](https://github.com/rknightion/meraki-dashboard-exporter/commit/aaa005018489fd432ac727cb3e104b231f0a1a5b))
* publish canonical agent documents ([924831b](https://github.com/rknightion/meraki-dashboard-exporter/commit/924831bf6e6d07f6c6bc39ec17cfb70f18a293d5))
* publish canonical agent documents ([e43926c](https://github.com/rknightion/meraki-dashboard-exporter/commit/e43926c41b3a1a8abf3db7e005e68394805c76c6))
* publish canonical agent documents ([b8d873a](https://github.com/rknightion/meraki-dashboard-exporter/commit/b8d873a0e78edf3ccb6d3743407ad3dcea36dc23))
* publish canonical agent documents ([b4ee197](https://github.com/rknightion/meraki-dashboard-exporter/commit/b4ee1979fd825dfd221793e03782229c6cfd5c60))
* publish canonical agent documents ([e026869](https://github.com/rknightion/meraki-dashboard-exporter/commit/e026869e35a56c0f7843aad37a0ea31f02eb47d5))
* publish canonical agent documents ([47a3479](https://github.com/rknightion/meraki-dashboard-exporter/commit/47a3479bd4db9e1653d181b961abc6c65f065102))
* publish canonical agent documents ([1d1fe84](https://github.com/rknightion/meraki-dashboard-exporter/commit/1d1fe84f261ddb72e73f518ac15cf5f31465c40e))
* publish canonical agent documents ([0df1348](https://github.com/rknightion/meraki-dashboard-exporter/commit/0df13488860e60a884bb6016c6fbf5e2d3018b94))
* publish canonical agent documents ([423fd06](https://github.com/rknightion/meraki-dashboard-exporter/commit/423fd06ca58ca1fb555db4389b1b2b1ec59ce176))
* publish canonical agent documents ([d5e7c99](https://github.com/rknightion/meraki-dashboard-exporter/commit/d5e7c9935497398761a1d4d956a201f69a8e4fe2))
* publish canonical agent documents ([c2afc29](https://github.com/rknightion/meraki-dashboard-exporter/commit/c2afc29ca1c39df52d07cc1e239ea54b23b8a1a9))
* publish canonical agent documents ([6351013](https://github.com/rknightion/meraki-dashboard-exporter/commit/635101368098e8e76fa497e30925f21fcfc4358f))
* publish canonical agent documents ([433ea99](https://github.com/rknightion/meraki-dashboard-exporter/commit/433ea998b1e6048908614cd49c06d3ba2a9ddf95))
* publish canonical agent documents ([955fcfd](https://github.com/rknightion/meraki-dashboard-exporter/commit/955fcfd0975818f3e7e991a64eb7cc6f8c14f8dd))
* publish canonical agent documents ([c3e6034](https://github.com/rknightion/meraki-dashboard-exporter/commit/c3e6034744f9d9de1d4665669e8995971e3277c5))
* publish canonical agent documents ([71936a1](https://github.com/rknightion/meraki-dashboard-exporter/commit/71936a1bc12cf22da2efde4f4e88cde56b6c0cd4))
* publish canonical agent documents ([2463c11](https://github.com/rknightion/meraki-dashboard-exporter/commit/2463c11fb43ae0490b4e8b198f0e937fcb52dda1))
* publish canonical agent documents ([821beb5](https://github.com/rknightion/meraki-dashboard-exporter/commit/821beb5688bae228dcfb518102a2408b4b19e4b2))
* publish canonical agent documents ([be7e06d](https://github.com/rknightion/meraki-dashboard-exporter/commit/be7e06d82f49995ecee5a3d678f60ecaeee3c892))
* publish canonical agent documents ([6a98d35](https://github.com/rknightion/meraki-dashboard-exporter/commit/6a98d355c9803a3161282c312febd4a2f76f829a))
* publish canonical agent documents ([0d9709f](https://github.com/rknightion/meraki-dashboard-exporter/commit/0d9709f75ec72e735882116de972a83c1d879414))
* publish canonical agent documents ([5042d95](https://github.com/rknightion/meraki-dashboard-exporter/commit/5042d958555137ef2ea8e2fcbee1aec58e0e1465))
* publish canonical agent documents ([833f1b5](https://github.com/rknightion/meraki-dashboard-exporter/commit/833f1b5a9d725a1d4abd042dc671a20f21bc92cb))
* publish canonical agent documents ([f446558](https://github.com/rknightion/meraki-dashboard-exporter/commit/f4465581fcd737c8caec8320cdce648d4677754d))
* publish canonical agent documents ([6995c1f](https://github.com/rknightion/meraki-dashboard-exporter/commit/6995c1f80875b7eed9580bd06e0421b0f4f5b756))
* publish canonical agent documents ([70bd757](https://github.com/rknightion/meraki-dashboard-exporter/commit/70bd75716c24597cc5c9da21d59637e9a4474fbf))
* publish canonical agent documents ([67caa2a](https://github.com/rknightion/meraki-dashboard-exporter/commit/67caa2a7efea3dd1deb35c85afb8d407c95c38d1))
* publish canonical agent documents ([a1b2fcc](https://github.com/rknightion/meraki-dashboard-exporter/commit/a1b2fccdb5c85121da5a478166e8337d4f070d72))
* publish canonical agent documents ([e00f458](https://github.com/rknightion/meraki-dashboard-exporter/commit/e00f4580622f599d6cde35a3cccb419d2a6c9919))

## [2.2.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.2.1...v2.2.2) (2026-09-24)


### Bug Fixes

* **scheduler:** skip family groups an org cannot reach (MDE-0072) ([3ec9498](https://github.com/rknightion/meraki-dashboard-exporter/commit/3ec94984f865cf4b264dcbc77b3eb141af91468b))
* **scheduler:** stop per-key-throttled groups spinning the collector loop (MDE-0072) ([cfba565](https://github.com/rknightion/meraki-dashboard-exporter/commit/cfba565e19b2d59f53d75fe3d56be4292ad4acca))


### Documentation

* publish canonical agent documents ([1274fbc](https://github.com/rknightion/meraki-dashboard-exporter/commit/1274fbc5fbcce889ba873ecffad5513a2443cb51))

## [2.2.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.2.0...v2.2.1) (2026-09-23)


### Bug Fixes

* throttle failed MX performance requests (MDE-0071) ([7a2268c](https://github.com/rknightion/meraki-dashboard-exporter/commit/7a2268c842494b2bf530a126d517e0cafcbc3afd)), closes [#785](https://github.com/rknightion/meraki-dashboard-exporter/issues/785)

## [2.2.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.1.1...v2.2.0) (2026-09-23)


### Features

* expose network tags as join metric (MDE-0070) ([00d0eb5](https://github.com/rknightion/meraki-dashboard-exporter/commit/00d0eb501d9305d73253863280fbd8c197a0b626))


### Documentation

* **agents:** name just ci as the gate for Dockerfile changes ([e3cfce6](https://github.com/rknightion/meraki-dashboard-exporter/commit/e3cfce68356d331b23874dbb369b79c51bef8bcb))
* publish canonical agent documents ([6873a0c](https://github.com/rknightion/meraki-dashboard-exporter/commit/6873a0ca2d0a46e0bb4c50df1c3efcd4f84b31e6))
* publish canonical agent documents ([11f332b](https://github.com/rknightion/meraki-dashboard-exporter/commit/11f332b270c1edb6724e5db828e097dd8cae98b8))
* publish canonical agent documents ([8c6ea40](https://github.com/rknightion/meraki-dashboard-exporter/commit/8c6ea4031498da050edd33955e2a9280da4bdb2a))
* publish canonical agent documents ([3bf43d0](https://github.com/rknightion/meraki-dashboard-exporter/commit/3bf43d065c930687adc9e03b4bd358af9426114e))
* publish canonical agent documents ([bea0f18](https://github.com/rknightion/meraki-dashboard-exporter/commit/bea0f1856d261383a7388ab370b7ad63fc64ecab))
* publish canonical agent documents ([53121d3](https://github.com/rknightion/meraki-dashboard-exporter/commit/53121d31015c4a1ea54e479dd9f488128afc7b78))
* record Camden network tag verification (MDE-0070) ([135f1f4](https://github.com/rknightion/meraki-dashboard-exporter/commit/135f1f458ffab323c12cabb74a1052d1d38345e4))

## [2.1.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.1.0...v2.1.1) (2026-09-21)


### Bug Fixes

* **docker:** keep USER as the exporter name, not a uid (MDE-0069) ([ea0cb0b](https://github.com/rknightion/meraki-dashboard-exporter/commit/ea0cb0b63e60a84576977cbf8a965d5214ce6dff))
* **docker:** unblock publication by refreshing the Alpine base pin (MDE-0069) ([075a2d5](https://github.com/rknightion/meraki-dashboard-exporter/commit/075a2d50d6ceb90168ae266544a5fb9c67ac7ff0))


### Documentation

* adopt canonical routing and bounded root rescue ([81daf70](https://github.com/rknightion/meraki-dashboard-exporter/commit/81daf700add73f97e42eef0b3684498177c8f4f4))
* publish canonical agent documents ([25321c6](https://github.com/rknightion/meraki-dashboard-exporter/commit/25321c655b4232994b141a05f3cf6e383f56b62d))
* publish canonical agent documents ([64a86a2](https://github.com/rknightion/meraki-dashboard-exporter/commit/64a86a205f0c242c29581e63386357f0ac531b48))
* publish public Backlog workspace ([9f2c91e](https://github.com/rknightion/meraki-dashboard-exporter/commit/9f2c91e0541f77801e6d49153df9612b63d19ad5))
* sync approved fan-out scheduling and route verification ([aedce6d](https://github.com/rknightion/meraki-dashboard-exporter/commit/aedce6d481110155a5bb9ad88b603a290f81b80a))
* sync cost-aware fan-out routing and prompt guidance ([186ccc4](https://github.com/rknightion/meraki-dashboard-exporter/commit/186ccc410c040df22ae07aefd414ea49e221b361))
* sync fan-out async decision-only guidance ([e850486](https://github.com/rknightion/meraki-dashboard-exporter/commit/e850486f87e9d05e42fef5fa63fcc73eaa3d0f2c))
* sync fixed Astra low orchestration and rescue routing ([22b4e99](https://github.com/rknightion/meraki-dashboard-exporter/commit/22b4e992bc144a94edf348c6c450df738536a83b))
* sync polling and integration contracts ([05045f2](https://github.com/rknightion/meraki-dashboard-exporter/commit/05045f23f7d859962703af154f7c2c1d88f77ecb))
* sync wave orchestration and existing-root contracts ([7dec601](https://github.com/rknightion/meraki-dashboard-exporter/commit/7dec601b473922bcf53c15ebd1f5b947979b4732))
* sync wave reliability and worktree contracts ([40bca7e](https://github.com/rknightion/meraki-dashboard-exporter/commit/40bca7e7aa35f52164251ddb1995d734feb84602))

## [2.1.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.0.1...v2.1.0) (2026-09-12)


### Features

* **clients:** expose client IP on meraki_client_info and evict superseded series ([0aaad79](https://github.com/rknightion/meraki-dashboard-exporter/commit/0aaad791625ec522e874d3ae753ed1eb7bbb3b6e))


### Bug Fixes

* report collectors disabled by their own flag as skipped (MDE-0067) ([a231a50](https://github.com/rknightion/meraki-dashboard-exporter/commit/a231a503b5cd9f469b7457f2ef4fbc04150ab42a))


### Documentation

* **agents:** repo root to AGENTS.md standard ([2362c2d](https://github.com/rknightion/meraki-dashboard-exporter/commit/2362c2d7649c3985e61abacc6641af357fd1ef5a))
* **agents:** review fix - .github/ to AGENTS.md standard ([9841c50](https://github.com/rknightion/meraki-dashboard-exporter/commit/9841c500f220f788271414113eb2f1785576e0cd))
* **agents:** review fix - charts/meraki-dashboard-exporter/ to AGENTS.md standard ([67c1f55](https://github.com/rknightion/meraki-dashboard-exporter/commit/67c1f551d3221380767be6097810157bc8f25925))
* **agents:** review fix - docs/ to AGENTS.md standard ([39f471a](https://github.com/rknightion/meraki-dashboard-exporter/commit/39f471a9b9f1bd61f9084e887de14f66c03ff942))
* **agents:** review fix - drop a past-tense clause from the chart file ([940ecf4](https://github.com/rknightion/meraki-dashboard-exporter/commit/940ecf4ee3206638c09c39b087a6a9843cfb9fa0))
* **agents:** review fix - grafana/ to AGENTS.md standard ([1d8ba41](https://github.com/rknightion/meraki-dashboard-exporter/commit/1d8ba419e2f544a00bc5db1dca96eec11a444ca0))
* **agents:** review fix - name the api-suggest recipe ([9e633ff](https://github.com/rknightion/meraki-dashboard-exporter/commit/9e633ffb468d904c6ca97ab8382c2b2158de7dd0))
* **agents:** review fix - restore dropped prohibitions and pointers in the root file ([17a1f26](https://github.com/rknightion/meraki-dashboard-exporter/commit/17a1f26cae971d72df5c4c9687fe7b1b059048f7))
* **agents:** review fix - restore the /ready and /status route contracts ([bce6a75](https://github.com/rknightion/meraki-dashboard-exporter/commit/bce6a7538d5f77aba3f6d88c380bb092673304d0))
* **agents:** review fix - restore the AsyncCollectorTestMixin helpers ([492b112](https://github.com/rknightion/meraki-dashboard-exporter/commit/492b1125dee81fad7bfaeaa357d89d900dffa6a1))
* **agents:** review fix - restore the availability-history solved-interval timespan ([bb7d2d9](https://github.com/rknightion/meraki-dashboard-exporter/commit/bb7d2d9ea481b98226eb3f697377a896c7661fd4))
* **agents:** review fix - restore the collector run timeout and the scheduler doc pointer ([16f0a21](https://github.com/rknightion/meraki-dashboard-exporter/commit/16f0a21c6cc054198389d98c9c97ff407cc81850))
* **agents:** review fix - restore the MR fold-in wiring, feature gates and CPU batching ([943c884](https://github.com/rknightion/meraki-dashboard-exporter/commit/943c88420bc96086824904ce0a0fadfb73d8cf3d))
* **agents:** review fix - restore the MX third-party VPN peer shape and MT dual-mode ([d5f583a](https://github.com/rknightion/meraki-dashboard-exporter/commit/d5f583a7f62c3505ba5b3e63435b7d42e218aea5))
* **agents:** review fix - restore the OrgHealthTracker backoff contract ([fc8cb83](https://github.com/rknightion/meraki-dashboard-exporter/commit/fc8cb83f2ee336ec366cf683fcb436be72e51240))
* **agents:** review fix - restore the sanctioned direct device-fetch list ([c73b88f](https://github.com/rknightion/meraki-dashboard-exporter/commit/c73b88fe863a4ea2c9fa5f17af9616c33bcf5acb))
* **agents:** review fix - scripts/ to AGENTS.md standard ([27d9e02](https://github.com/rknightion/meraki-dashboard-exporter/commit/27d9e028c9e29fe1547dcea9c1e2552caee25421))
* **agents:** src/meraki_dashboard_exporter to AGENTS.md standard ([b832ff2](https://github.com/rknightion/meraki-dashboard-exporter/commit/b832ff21de8189178dc1c49efc0c608cfc60f79d))
* **agents:** src/meraki_dashboard_exporter/api to AGENTS.md standard ([6b7f5bc](https://github.com/rknightion/meraki-dashboard-exporter/commit/6b7f5bcab5fcfb8aafb421862b3bcd431e2f522a))
* **agents:** src/meraki_dashboard_exporter/collectors to AGENTS.md standard ([14f1ba7](https://github.com/rknightion/meraki-dashboard-exporter/commit/14f1ba7da970b6c8ceb2db71b088a536ce10ff4b))
* **agents:** src/meraki_dashboard_exporter/collectors/devices to AGENTS.md standard ([af34c80](https://github.com/rknightion/meraki-dashboard-exporter/commit/af34c80b8aed65b456dcad5020d404645462a867))
* **agents:** src/meraki_dashboard_exporter/collectors/devices/mr to AGENTS.md standard ([5b15964](https://github.com/rknightion/meraki-dashboard-exporter/commit/5b159642e24cf939f0247d00b6cfa2c25b5bbd32))
* **agents:** src/meraki_dashboard_exporter/collectors/network_health_collectors to AGENTS.md standard ([19f6850](https://github.com/rknightion/meraki-dashboard-exporter/commit/19f685079e7ff6ee24614006e06a69722e739a19))
* **agents:** src/meraki_dashboard_exporter/collectors/organization_collectors to AGENTS.md standard ([181edd4](https://github.com/rknightion/meraki-dashboard-exporter/commit/181edd4e89de1882acd36ec8b1cbcafa3e361ecf))
* **agents:** src/meraki_dashboard_exporter/core to AGENTS.md standard ([95f077c](https://github.com/rknightion/meraki-dashboard-exporter/commit/95f077c1727a726f1be4a1017a13a30a5361bad9))
* **agents:** src/meraki_dashboard_exporter/services to AGENTS.md standard ([5021d0c](https://github.com/rknightion/meraki-dashboard-exporter/commit/5021d0cffd306b1c75a17f35b1b238283a0d86ec))
* **agents:** tests to AGENTS.md standard ([9eb8825](https://github.com/rknightion/meraki-dashboard-exporter/commit/9eb8825208bb5dec24de294e8ba98822b0b4d120))
* **agents:** tools/apidrift to AGENTS.md standard ([d8374e5](https://github.com/rknightion/meraki-dashboard-exporter/commit/d8374e5df127feb3055364136da7a8b681e52d84))
* align recovery contracts and compaction evidence ([0c3f353](https://github.com/rknightion/meraki-dashboard-exporter/commit/0c3f353dd4c7745b7360cb3eabe05d1881020de6))
* name the auto-close trailer as a way to close an external issue ([ca07453](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca07453f54c7657214511cd7f20c66255f4ff877))
* sync agent-docs, a wave's launch message is a file not a chat block ([6bddf1c](https://github.com/rknightion/meraki-dashboard-exporter/commit/6bddf1c3f6ec66248ecc2da6d94fd1f64f826af3))
* sync Astra routing and default wave reports to files ([20dca12](https://github.com/rknightion/meraki-dashboard-exporter/commit/20dca128f2d1ec6b19270c6c59e95306a02d7dde))
* sync authorised Astra root judgement ([ccb4f2f](https://github.com/rknightion/meraki-dashboard-exporter/commit/ccb4f2fb4e1035579fb15ac0617b15cca08703fe))
* sync authorised Astra root judgement ([8bb8e9b](https://github.com/rknightion/meraki-dashboard-exporter/commit/8bb8e9b6686c377387cf0d9dd05b88b246ce4c51))
* sync fan-out protocol from agent-docs ad7abd2 ([449e5c1](https://github.com/rknightion/meraki-dashboard-exporter/commit/449e5c1f4003a7f38ce5aef35e4bd19ff647048d))
* sync fan-out protocol, delegated root authority for unattended runs ([ca8777c](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca8777c55b5ef74257701738c03d6410dce6b82f))
* sync fan-out protocol, explicit add does not bound the commit ([f0909c3](https://github.com/rknightion/meraki-dashboard-exporter/commit/f0909c3ac534985915830236d54da08dd291c78d))
* sync nineteen-worker Codex fan-out guidance ([bb0d2c0](https://github.com/rknightion/meraki-dashboard-exporter/commit/bb0d2c0e2dc96a355a69b141f1fd3f931dd550a1))
* sync optional Astra fan-out routing and run contracts ([ae44661](https://github.com/rknightion/meraki-dashboard-exporter/commit/ae44661a69034d6943929919f7fb7d6931f78962))
* sync root async question policy ([66bd554](https://github.com/rknightion/meraki-dashboard-exporter/commit/66bd554c0be984e929d5292ed74df33a52b4a4be))
* sync same-session fan-out recovery contract ([2156a0b](https://github.com/rknightion/meraki-dashboard-exporter/commit/2156a0b23e56be79eb326de227ba0bf88fb27dff))
* sync wave-root stage authority and lab-Mac GUI gate ([8864abb](https://github.com/rknightion/meraki-dashboard-exporter/commit/8864abb07f0c39de2a682c752a2013041ceda922))

## [2.0.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v2.0.0...v2.0.1) (2026-09-04)


### Bug Fixes

* clear post-v2 audit invariants ([5e8d9c2](https://github.com/rknightion/meraki-dashboard-exporter/commit/5e8d9c23b76a2f2edd531c15c776cbfbcc9134fa))
* **helm:** validate independent OTLP channels (MDE-0061) ([31c1d25](https://github.com/rknightion/meraki-dashboard-exporter/commit/31c1d2596b6a7fae54ca89e302c01d3d0ad829c0))
* **http:** bound client page work (MDE-0058) ([92c3ae7](https://github.com/rknightion/meraki-dashboard-exporter/commit/92c3ae7574a5909f81136c52acb4d44066417d44))
* **ms:** repair both live switch defects found by the v2 soak ([84aa7e8](https://github.com/rknightion/meraki-dashboard-exporter/commit/84aa7e8e6be91c0176202688b1d3c4ecbc998775))
* **observability:** preserve configured OTel resources (MDE-0055) ([822c6f4](https://github.com/rknightion/meraki-dashboard-exporter/commit/822c6f409ff7e03701aa4100ed3535232f00b825))
* **organization:** expire stale application categories (MDE-0049) ([517f5c8](https://github.com/rknightion/meraki-dashboard-exporter/commit/517f5c828ee2677b53de6fa2f5c835b50df9ffab))


### Documentation

* re-import the fan-out protocol at c1e6cb0 ([5535233](https://github.com/rknightion/meraki-dashboard-exporter/commit/5535233024755c927f4d9d28e9bc363dd716c454))

## [2.0.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v1.0.2...v2.0.0) (2026-09-03)


### ⚠ BREAKING CHANGES

* migrate task surface to just

### Features

* **apidrift:** acknowledge file, quieter tracker, actionable-first report ([a286fac](https://github.com/rknightion/meraki-dashboard-exporter/commit/a286fac8dae3cf5a11db0b76b812cfad39fc8808)), closes [#693](https://github.com/rknightion/meraki-dashboard-exporter/issues/693)
* **apidrift:** flag deprecated consumed ops, stop mis-reporting untyped responses ([b354e02](https://github.com/rknightion/meraki-dashboard-exporter/commit/b354e0265f0d7f4d766a6c166008478223c27ff7)), closes [#690](https://github.com/rknightion/meraki-dashboard-exporter/issues/690)
* **api:** route SDK traffic through one facade ([1997aec](https://github.com/rknightion/meraki-dashboard-exporter/commit/1997aec37a93343fc002cdfeebcb7bdd4d87b7fe)), closes [#698](https://github.com/rknightion/meraki-dashboard-exporter/issues/698)
* **chart:** add Artifact Hub metadata and point home at the docs site ([b517424](https://github.com/rknightion/meraki-dashboard-exporter/commit/b51742446d93c54af0462fd64eaea9f189031823))
* close v2 ship blockers (MDE-0001, MDE-0047) ([2844a98](https://github.com/rknightion/meraki-dashboard-exporter/commit/2844a98b60b207cd5844127c46e07b4560d214bd))
* **docs:** take the fleet project icon for the site logo and favicon ([e403066](https://github.com/rknightion/meraki-dashboard-exporter/commit/e403066d0eb408607b4f054bde6f950f20ee7d60))
* **docs:** take the fleet-generated social card ([e1ad7bb](https://github.com/rknightion/meraki-dashboard-exporter/commit/e1ad7bb4c06622339abddbaefc57589f895f2f75))
* **hardening:** bound collection and preserve availability ([16e5f3b](https://github.com/rknightion/meraki-dashboard-exporter/commit/16e5f3be5aacafd6bc6ff81106378f56a86881af)), closes [#699](https://github.com/rknightion/meraki-dashboard-exporter/issues/699) [#701](https://github.com/rknightion/meraki-dashboard-exporter/issues/701) [#702](https://github.com/rknightion/meraki-dashboard-exporter/issues/702) [#704](https://github.com/rknightion/meraki-dashboard-exporter/issues/704) [#705](https://github.com/rknightion/meraki-dashboard-exporter/issues/705) [#706](https://github.com/rknightion/meraki-dashboard-exporter/issues/706) [#708](https://github.com/rknightion/meraki-dashboard-exporter/issues/708) [#709](https://github.com/rknightion/meraki-dashboard-exporter/issues/709) [#723](https://github.com/rknightion/meraki-dashboard-exporter/issues/723) [#725](https://github.com/rknightion/meraki-dashboard-exporter/issues/725)
* mint release-please token from the OpenBao broker ([0f9c03c](https://github.com/rknightion/meraki-dashboard-exporter/commit/0f9c03c289c143d314dcd1b42e5357dca4275dc3))
* mint the docs-sync token from the OpenBao broker ([3086631](https://github.com/rknightion/meraki-dashboard-exporter/commit/308663137b1f2d1cfea2076c44e9b18df927c254))
* **ui:** adopt design system v2 (MDE-0030) ([ff5631b](https://github.com/rknightion/meraki-dashboard-exporter/commit/ff5631bf8a98d2810ae0d8c1f76595dc411931b6))


### Bug Fixes

* **api:** enforce Meraki credential origin boundary ([ca8b938](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca8b938b1318aea0c97d73381f13eca58feba1e0)), closes [#697](https://github.com/rknightion/meraki-dashboard-exporter/issues/697)
* **app:** bound registry-serving admission instead of queueing scrapes (MDE-0029) ([b5bbbbe](https://github.com/rknightion/meraki-dashboard-exporter/commit/b5bbbbe82194e0b688db8d54fb39b73c55baf577))
* apply CodeRabbit auto-fixes ([9ac78e7](https://github.com/rknightion/meraki-dashboard-exporter/commit/9ac78e788c76cec0bf263ca3f9c1616c38c8f7cf))
* author is Rob Knight, not Rob Knighton ([3e7bd82](https://github.com/rknightion/meraki-dashboard-exporter/commit/3e7bd82d3679fdb1b19b52164ddffec9ac43cfcf))
* **auto-rc:** pass the publish secrets the RC path needs ([28850f5](https://github.com/rknightion/meraki-dashboard-exporter/commit/28850f5fee812536c8f179a5a958485b4465d926))
* **cardinality:** reconcile exposed series and evict maps ([349e8ed](https://github.com/rknightion/meraki-dashboard-exporter/commit/349e8edfaf56c241b46ef99f5b90cd96fca64411)), closes [#711](https://github.com/rknightion/meraki-dashboard-exporter/issues/711)
* **cardinality:** separate exporter instrumentation ([edf538f](https://github.com/rknightion/meraki-dashboard-exporter/commit/edf538fb6a4c757da9f62a9d8dd2d4efce46d6f5)), closes [#726](https://github.com/rknightion/meraki-dashboard-exporter/issues/726)
* **ci:** give the lockfile push job its own tailnet identity ([b8bbf46](https://github.com/rknightion/meraki-dashboard-exporter/commit/b8bbf46fd3ee2b7f5ba2a83d999efb9e90004e05))
* **ci:** repin corrected publication gate (MDE-0003) ([4209175](https://github.com/rknightion/meraki-dashboard-exporter/commit/42091751fa02f87e6c781dd89ef13719eef27363))
* **clients:** schedule only enabled child groups ([fd5cb69](https://github.com/rknightion/meraki-dashboard-exporter/commit/fd5cb69524ec4e1a88c55ad4adf52d5f59dbd6fe)), closes [#703](https://github.com/rknightion/meraki-dashboard-exporter/issues/703)
* close six remaining audit gaps ([7309957](https://github.com/rknightion/meraki-dashboard-exporter/commit/730995771650826c5a262d3e3a716d3640e43a75))
* **concurrency:** apply backpressure before allocation ([9e97504](https://github.com/rknightion/meraki-dashboard-exporter/commit/9e975040e87b1582467a3444351139de7855154d)), closes [#710](https://github.com/rknightion/meraki-dashboard-exporter/issues/710)
* **control:** fail closed and serialize forced runs ([40e24f8](https://github.com/rknightion/meraki-dashboard-exporter/commit/40e24f82315719387bc7fd17242996ca291e43ad)), closes [#695](https://github.com/rknightion/meraki-dashboard-exporter/issues/695)
* **core:** bound executor shutdown joins (MDE-0010) ([361845c](https://github.com/rknightion/meraki-dashboard-exporter/commit/361845c5044f8a56e5a9f83f5c1b4aca5ea539ee))
* **core:** close runtime hardening tasks (MDE-0031-MDE-0043) ([c951d6c](https://github.com/rknightion/meraki-dashboard-exporter/commit/c951d6cb0687905d325d64e2aa7191835cc24716))
* **deps:** update dependency meraki to v4.4.0 ([#685](https://github.com/rknightion/meraki-dashboard-exporter/issues/685)) ([b061c82](https://github.com/rknightion/meraki-dashboard-exporter/commit/b061c82513f7e9991b87edf4ca37cb2e4e82bdb4))
* **docker:** move the base image to Debian 13 trixie ([a3b131e](https://github.com/rknightion/meraki-dashboard-exporter/commit/a3b131ef074d089c9b453ea7f08e1ec6403d6143))
* **docs:** give the full metrics list a title of its own ([d3d9b65](https://github.com/rknightion/meraki-dashboard-exporter/commit/d3d9b65d61da04cbcd5ecc921b293b0951cddd1e))
* **docs:** make generators fail on under-reporting ([0410fc2](https://github.com/rknightion/meraki-dashboard-exporter/commit/0410fc263af8da7e98786309d29d2b2fb2956db9)), closes [#719](https://github.com/rknightion/meraki-dashboard-exporter/issues/719)
* **docs:** stop the metrics generator fighting the committed catalog title ([ce03473](https://github.com/rknightion/meraki-dashboard-exporter/commit/ce034737f58556b8a335845e7d04e3d6dbcb416b))
* drain lifecycle resources on shutdown ([f2feb5d](https://github.com/rknightion/meraki-dashboard-exporter/commit/f2feb5dff0d77d393ea96d18925ff5351864b568)), closes [#714](https://github.com/rknightion/meraki-dashboard-exporter/issues/714)
* **helm:** give kubeconform the CRD schemas for ServiceMonitor + PrometheusRule ([f2f3e3b](https://github.com/rknightion/meraki-dashboard-exporter/commit/f2f3e3b4066255da29ea9eb5d7531661aaf783f2))
* **helm:** restore the doubled braces in the CRD schema URL ([159a40a](https://github.com/rknightion/meraki-dashboard-exporter/commit/159a40ab6f5c10539c5a64dffde238d8a8e4da17))
* isolate release lock workflow secret ([26505fd](https://github.com/rknightion/meraki-dashboard-exporter/commit/26505fd73b3d45ec5e8713559d75587b998ccd56))
* isolate release lock workflow secret ([66865c5](https://github.com/rknightion/meraki-dashboard-exporter/commit/66865c58ab371c3624e69356b357d42143c2a899))
* **observability:** record traced collector metrics once (MDE-0001) ([9eacf8a](https://github.com/rknightion/meraki-dashboard-exporter/commit/9eacf8a20d179186cf926a2719ff656855c01a61))
* **pacing:** align burst default with Meraki budget ([d5adf5b](https://github.com/rknightion/meraki-dashboard-exporter/commit/d5adf5b0ae2c7bcb04067a70e04b0661678ac2fa)), closes [#700](https://github.com/rknightion/meraki-dashboard-exporter/issues/700)
* pass the JWT role explicitly for docs-sync ([a148a86](https://github.com/rknightion/meraki-dashboard-exporter/commit/a148a861796afd33a58e894a527534cc391150f7))
* **privacy:** prevent client MAC identifier leakage ([2d73c8d](https://github.com/rknightion/meraki-dashboard-exporter/commit/2d73c8db4fb0458e567ea34fec51e9cfc1efecee)), closes [#696](https://github.com/rknightion/meraki-dashboard-exporter/issues/696)
* refuse invalid startup configurations ([75a36e2](https://github.com/rknightion/meraki-dashboard-exporter/commit/75a36e2262ba7061a9baba0738c6c6bc7c39afb9)), closes [#716](https://github.com/rknightion/meraki-dashboard-exporter/issues/716)
* remove hub build artifacts committed by mistake ([76e6147](https://github.com/rknightion/meraki-dashboard-exporter/commit/76e61478276c853b8d112db17da0d4ca1fcd2cdd))
* resolve release 1.1 review findings ([7327153](https://github.com/rknightion/meraki-dashboard-exporter/commit/73271532bc0d193f2182e585d585b5a31828a8b3))
* revive the lockfile workflow and mint its push token from OpenBao ([bc8c1a9](https://github.com/rknightion/meraki-dashboard-exporter/commit/bc8c1a96cfeea6a6d9f26bfcbe5deca2c93b25db))
* **scheduler:** enforce one collector run deadline (MDE-0009) ([223b5f2](https://github.com/rknightion/meraki-dashboard-exporter/commit/223b5f2d81dea2b106cfadedc9dbdf56568052db))
* **scheduler:** fail open for minimal scheduler doubles ([02c0f17](https://github.com/rknightion/meraki-dashboard-exporter/commit/02c0f17dcde99d95591da1ce6eb867b00d4a8a6e))
* **scheduler:** restore explicit profile gate (MDE-0008) ([3ac6c67](https://github.com/rknightion/meraki-dashboard-exporter/commit/3ac6c67cb815e527d0ae4af6b558be6e3d792e02))
* **security:** bind API credentials to configured origin (MDE-0007) ([163e16b](https://github.com/rknightion/meraki-dashboard-exporter/commit/163e16bcf8661c3c0fe9b79cc2222fd198e89127))
* **security:** populate and bind the reviewed Trivy exception policy (MDE-0003) ([3b311fe](https://github.com/rknightion/meraki-dashboard-exporter/commit/3b311fece8e2fa0a157c3213852107df0185ef3f))
* **webhooks:** reject stale and replayed alerts ([26813ed](https://github.com/rknightion/meraki-dashboard-exporter/commit/26813eddea68fe66b8aa7c4035f738f8727c011f)), closes [#715](https://github.com/rknightion/meraki-dashboard-exporter/issues/715)
* **webhooks:** return idempotent delivery outcomes (MDE-0011) ([cbf77b4](https://github.com/rknightion/meraki-dashboard-exporter/commit/cbf77b48d91b1596201ec90807fdac5da0a62471))


### Documentation

* adopt the m7kni.io inverted docs model ([57fea59](https://github.com/rknightion/meraki-dashboard-exporter/commit/57fea5998defc37adb45847b8fd9ce7aa09ebb38))
* **agents:** the issues are deleted, so state the real counts ([50b36d6](https://github.com/rknightion/meraki-dashboard-exporter/commit/50b36d63f844288cd6b9d9865f2f9c2da602f051))
* **archive:** archive the GitHub Issues tracker before deleting it ([1ed3db3](https://github.com/rknightion/meraki-dashboard-exporter/commit/1ed3db3d2fd4d335fdfbd5a435f1ce71204975dc))
* **assets:** replace the social card with one for this project ([0fd660b](https://github.com/rknightion/meraki-dashboard-exporter/commit/0fd660beecc385eb2473c9e6f4896cb81e89e0da))
* **backlog:** sync fan-out protocol — CodeRabbit review gate ([b731513](https://github.com/rknightion/meraki-dashboard-exporter/commit/b7315139a69d809b665c8672547add184057a7b9))
* **backlog:** sync fan-out protocol — success criteria vs write authority ([128ae08](https://github.com/rknightion/meraki-dashboard-exporter/commit/128ae08d8b1912923bb1d8ebbaf4b420b5efca4b))
* correct operational and generated references ([61e49fe](https://github.com/rknightion/meraki-dashboard-exporter/commit/61e49fe19251b768085e1726e302acde5431f335)), closes [#720](https://github.com/rknightion/meraki-dashboard-exporter/issues/720)
* drop MathJax — the hub renders maths at build time now ([0bc204c](https://github.com/rknightion/meraki-dashboard-exporter/commit/0bc204cc6ec6ddde5492ac3a44b3350bcb5c245d))
* drop the ES6 polyfill and the dead sitemap priority ([29ba66f](https://github.com/rknightion/meraki-dashboard-exporter/commit/29ba66f173c1bb71104ac956f1fdab69a02a19e0))
* finalize MDE-0028 ([2d745fe](https://github.com/rknightion/meraki-dashboard-exporter/commit/2d745fec25f2ec10fcc44d57323fad5a2e3c0f69))
* fix broken internal links ([9557435](https://github.com/rknightion/meraki-dashboard-exporter/commit/9557435ac3aa5d4790980d004f772e9df0b495e0))
* format network health example (MDE-0045) ([ddf2d0e](https://github.com/rknightion/meraki-dashboard-exporter/commit/ddf2d0ecd30d7873149e0abd76fa36b4fc836f66))
* improve search result descriptions ([ff81677](https://github.com/rknightion/meraki-dashboard-exporter/commit/ff81677a3f1728b818198a95a183068ec8d490a0))
* **otel:** clarify resource version queries ([ae4ea9a](https://github.com/rknightion/meraki-dashboard-exporter/commit/ae4ea9a29b81c2bfb8804bd341f55072e65bb8d2)), closes [#664](https://github.com/rknightion/meraki-dashboard-exporter/issues/664)
* put a copy-paste quickstart on the landing page ([f40edc4](https://github.com/rknightion/meraki-dashboard-exporter/commit/f40edc445e8a5d4bd3218b0867639db38accabe2))
* re-import fan-out protocol (context-cost rules) ([a697e2b](https://github.com/rknightion/meraki-dashboard-exporter/commit/a697e2b9d6e4fbe9bde50ffc1d814f20f326c86b))
* re-render the fan-out protocol from agent-docs ([d8a3898](https://github.com/rknightion/meraki-dashboard-exporter/commit/d8a389803a68b890f5c58decd2d069f630fc6982))
* re-render the fan-out protocol from agent-docs 711db6c ([f5dbe85](https://github.com/rknightion/meraki-dashboard-exporter/commit/f5dbe85ace8294b63ad0974cb91efc6875deea69))
* re-render the fan-out protocol from agent-docs b0d76d8 ([4fab492](https://github.com/rknightion/meraki-dashboard-exporter/commit/4fab492a0100d1312a422a9840c3e635b47615e4))
* **readme:** lead with what the project is ([b86ec3e](https://github.com/rknightion/meraki-dashboard-exporter/commit/b86ec3ea1ca28086548cc9a5ed66d6a2f869478d))
* reconcile agent contracts (MDE-0045) ([18f5119](https://github.com/rknightion/meraki-dashboard-exporter/commit/18f5119eadbeaac60b0ec0091881d3e2a8187ac1))
* reconcile Wave 2 instruction contracts (MDE-0046) ([8cb8ae0](https://github.com/rknightion/meraki-dashboard-exporter/commit/8cb8ae039c3617f1f6e029756c9e3a4ff9ba2ed2))
* record collector extension seam costs ([6d03473](https://github.com/rknightion/meraki-dashboard-exporter/commit/6d034732e1581bc98154fa9f98246d1f63338c37)), closes [#722](https://github.com/rknightion/meraki-dashboard-exporter/issues/722)
* repoint moved repo references after the org consolidation ([f185b24](https://github.com/rknightion/meraki-dashboard-exporter/commit/f185b24a92b218819f04b152961b9d8a9c14c6a0))
* **support:** publish device verification levels ([15da33c](https://github.com/rknightion/meraki-dashboard-exporter/commit/15da33c5f1249e70625d588a6de236999ded287a)), closes [#718](https://github.com/rknightion/meraki-dashboard-exporter/issues/718)
* **tracker:** align canonical fan-out protocol ([61eeb4c](https://github.com/rknightion/meraki-dashboard-exporter/commit/61eeb4c8b7f2690abf51a004419677d9484d4881))
* **tracker:** correct the canonical owner in the rendered header ([22e11f5](https://github.com/rknightion/meraki-dashboard-exporter/commit/22e11f5bf7ee7b89127e51e287cec08475631e0f))
* **tracker:** normalise the closed-issues doc title ([08f5a6f](https://github.com/rknightion/meraki-dashboard-exporter/commit/08f5a6fceb742520e11a81c13547ef7d1941ccca))
* **tracker:** re-import the fan-out protocol from canonical ([69ecd2e](https://github.com/rknightion/meraki-dashboard-exporter/commit/69ecd2ee494d23b293e0de9febb167779eb471d7))
* **tracker:** render agent documents from the canonical source ([affb156](https://github.com/rknightion/meraki-dashboard-exporter/commit/affb1568c574e442b499bd06fb5f7889078f5b9f))


### Miscellaneous

* migrate task surface to just ([f731df4](https://github.com/rknightion/meraki-dashboard-exporter/commit/f731df4a72b5824caa72074c70fcc260354850d5))

## [1.0.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v1.0.1...v1.0.2) (2026-07-20)


### Bug Fixes

* **deps:** update dependency meraki to v4.3.1 ([#665](https://github.com/rknightion/meraki-dashboard-exporter/issues/665)) ([b81e8a5](https://github.com/rknightion/meraki-dashboard-exporter/commit/b81e8a542d94c119a673d039adf6dd75d3343ea5))
* **mr:** add serial to shared device_lookup so per-device metrics don't collapse ([afe2562](https://github.com/rknightion/meraki-dashboard-exporter/commit/afe2562c099d59892ca06429a39cac368af6cf50)), closes [#669](https://github.com/rknightion/meraki-dashboard-exporter/issues/669)

## [1.0.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v1.0.0...v1.0.1) (2026-07-14)


### Bug Fixes

* **ci:** create api-drift label before upserting the drift tracking issue ([2c72cfb](https://github.com/rknightion/meraki-dashboard-exporter/commit/2c72cfb4d66e42aea733de372e6f688a62f05bbc))
* **deps:** update dependency meraki to v4 ([#655](https://github.com/rknightion/meraki-dashboard-exporter/issues/655)) ([94ec491](https://github.com/rknightion/meraki-dashboard-exporter/commit/94ec491753d3c2ef91e50ca278c724d8d1d5cfda))

## [1.0.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.31.0...v1.0.0) (2026-07-03)


### ⚠ BREAKING CHANGES

* **scheduler:** de-tier the dispatch layer — per-collector group-clocked loops
* **scheduler:** #617 wave 2 — endpoint-group gating across all fetch sites
* **core:** per-family cardinality budgets — alarm on breach, stop deleting live series
* **config:** config-surface hardening, startup validation & single-org contract
* **clients:** ID-only numeric series + meraki_client_info join, capped & expiration-tracked (MET-07/SCALE-06)
* **metrics:** drop mutable name labels from numeric series, join via _info (MET-08)
* **metrics:** coordinated v1 metric naming & unit sweep

### Features

* **api:** proxy/custom-CA support, friendly 401, drop dead login-security cache ([3cc9fb2](https://github.com/rknightion/meraki-dashboard-exporter/commit/3cc9fb257b5aa4a6c1eb46b79e1fc3123591a8ff)), closes [#586](https://github.com/rknightion/meraki-dashboard-exporter/issues/586) [#589](https://github.com/rknightion/meraki-dashboard-exporter/issues/589) [#551](https://github.com/rknightion/meraki-dashboard-exporter/issues/551)
* **chart,docs:** starter Prometheus alert rules + Helm prometheusRule template ([#569](https://github.com/rknightion/meraki-dashboard-exporter/issues/569)) ([410575b](https://github.com/rknightion/meraki-dashboard-exporter/commit/410575baaf696cd8541aae5ec5a6e6c7848a432b))
* **chart:** singleton guards, optional NetworkPolicy/Ingress/HPA, scale-based sizing + webhook TLS docs ([a8740e5](https://github.com/rknightion/meraki-dashboard-exporter/commit/a8740e53f2e14e182666f233db0ba4566f392f7a)), closes [#560](https://github.com/rknightion/meraki-dashboard-exporter/issues/560) [#563](https://github.com/rknightion/meraki-dashboard-exporter/issues/563) [#600](https://github.com/rknightion/meraki-dashboard-exporter/issues/600) [#601](https://github.com/rknightion/meraki-dashboard-exporter/issues/601) [#318](https://github.com/rknightion/meraki-dashboard-exporter/issues/318)
* **clients:** DNS resolver Prometheus metrics + bounded DNS/client-store memory ([d2c99b9](https://github.com/rknightion/meraki-dashboard-exporter/commit/d2c99b9e1960ba33e0fecfea4968da886556dec5)), closes [#319](https://github.com/rknightion/meraki-dashboard-exporter/issues/319) [#543](https://github.com/rknightion/meraki-dashboard-exporter/issues/543)
* **clients:** ID-only numeric series + meraki_client_info join, capped & expiration-tracked (MET-07/SCALE-06) ([63221da](https://github.com/rknightion/meraki-dashboard-exporter/commit/63221da75c4ab8a6676b45668c40bf4fbe598d51)), closes [#533](https://github.com/rknightion/meraki-dashboard-exporter/issues/533)
* **collectors:** M3 high-value new signal (MR/MX/org/MT) ([639526b](https://github.com/rknightion/meraki-dashboard-exporter/commit/639526b23177f30fde8cad2bbbf1353e89fe861b)), closes [#259](https://github.com/rknightion/meraki-dashboard-exporter/issues/259) [#260](https://github.com/rknightion/meraki-dashboard-exporter/issues/260) [#261](https://github.com/rknightion/meraki-dashboard-exporter/issues/261) [#262](https://github.com/rknightion/meraki-dashboard-exporter/issues/262) [#263](https://github.com/rknightion/meraki-dashboard-exporter/issues/263) [#264](https://github.com/rknightion/meraki-dashboard-exporter/issues/264) [#265](https://github.com/rknightion/meraki-dashboard-exporter/issues/265) [#266](https://github.com/rknightion/meraki-dashboard-exporter/issues/266) [#267](https://github.com/rknightion/meraki-dashboard-exporter/issues/267) [#268](https://github.com/rknightion/meraki-dashboard-exporter/issues/268) [#269](https://github.com/rknightion/meraki-dashboard-exporter/issues/269)
* **config:** add scale/cardinality settings; default rate_limit_shared_fraction to 0.8 ([2c2c7e5](https://github.com/rknightion/meraki-dashboard-exporter/commit/2c2c7e536af3af12c977b75b3f4b1955952d8334)), closes [#550](https://github.com/rknightion/meraki-dashboard-exporter/issues/550) [#556](https://github.com/rknightion/meraki-dashboard-exporter/issues/556)
* **config:** config-surface hardening, startup validation & single-org contract ([c98f0ad](https://github.com/rknightion/meraki-dashboard-exporter/commit/c98f0adc7f27521484da97508014d78180ad2419)), closes [#310](https://github.com/rknightion/meraki-dashboard-exporter/issues/310) [#514](https://github.com/rknightion/meraki-dashboard-exporter/issues/514) [#515](https://github.com/rknightion/meraki-dashboard-exporter/issues/515) [#518](https://github.com/rknightion/meraki-dashboard-exporter/issues/518) [#522](https://github.com/rknightion/meraki-dashboard-exporter/issues/522) [#529](https://github.com/rknightion/meraki-dashboard-exporter/issues/529) [#564](https://github.com/rknightion/meraki-dashboard-exporter/issues/564) [#585](https://github.com/rknightion/meraki-dashboard-exporter/issues/585) [#587](https://github.com/rknightion/meraki-dashboard-exporter/issues/587) [#588](https://github.com/rknightion/meraki-dashboard-exporter/issues/588) [#590](https://github.com/rknightion/meraki-dashboard-exporter/issues/590) [#598](https://github.com/rknightion/meraki-dashboard-exporter/issues/598) [#599](https://github.com/rknightion/meraki-dashboard-exporter/issues/599)
* **config:** default logs to JSON; clarify the two concurrency knobs ([1e4ee31](https://github.com/rknightion/meraki-dashboard-exporter/commit/1e4ee31191afa87ad13923af4c7181df2ad904a4)), closes [#636](https://github.com/rknightion/meraki-dashboard-exporter/issues/636) [#640](https://github.com/rknightion/meraki-dashboard-exporter/issues/640)
* **core:** opt-in ManagedTaskGroup all-failed propagation (raise_on_all_failed) ([aff2ed4](https://github.com/rknightion/meraki-dashboard-exporter/commit/aff2ed4b2a26ab2cbd7b391f5eae19372180fd7f)), closes [#510](https://github.com/rknightion/meraki-dashboard-exporter/issues/510)
* **devices:** close M2 device-coverage gaps (MG/MV/MS/MX) ([0a21fec](https://github.com/rknightion/meraki-dashboard-exporter/commit/0a21fec06a61c335bb4260c5002e80b4f8c2191a)), closes [#252](https://github.com/rknightion/meraki-dashboard-exporter/issues/252) [#253](https://github.com/rknightion/meraki-dashboard-exporter/issues/253) [#254](https://github.com/rknightion/meraki-dashboard-exporter/issues/254) [#255](https://github.com/rknightion/meraki-dashboard-exporter/issues/255) [#256](https://github.com/rknightion/meraki-dashboard-exporter/issues/256) [#257](https://github.com/rknightion/meraki-dashboard-exporter/issues/257) [#258](https://github.com/rknightion/meraki-dashboard-exporter/issues/258)
* **docs:** align docs site with m7kni.io brand + server-side SEO/LLM metadata ([6486bbd](https://github.com/rknightion/meraki-dashboard-exporter/commit/6486bbdb0287a493abdeeb10ba7238bc09dfa86b)), closes [#628](https://github.com/rknightion/meraki-dashboard-exporter/issues/628)
* **grafana:** v2 dashboard + alerting rebuild; retire frozen dashboards/ ([4ac87a8](https://github.com/rknightion/meraki-dashboard-exporter/commit/4ac87a825fb32512c145c6bca30402035942ac7f))
* **helm:** generate all config knobs into the chart from the config schema ([9dbb7a7](https://github.com/rknightion/meraki-dashboard-exporter/commit/9dbb7a7c9d43d913f683a9cc1736e26b29b90559))
* **metrics:** add meraki_exporter_build_info{version,commit} gauge (MET-10) ([be1ed71](https://github.com/rknightion/meraki-dashboard-exporter/commit/be1ed719bc2ff54ccde39927b49022a2fabe2f47)), closes [#537](https://github.com/rknightion/meraki-dashboard-exporter/issues/537)
* **metrics:** API requests by operation (bounded, no PII) ([#274](https://github.com/rknightion/meraki-dashboard-exporter/issues/274)) ([8084b8b](https://github.com/rknightion/meraki-dashboard-exporter/commit/8084b8ba415c24464abf1e1b58f7de390061b3b0))
* **metrics:** coordinated v1 metric naming & unit sweep ([416a26a](https://github.com/rknightion/meraki-dashboard-exporter/commit/416a26a20b3dc509a43370df62f99d827c895b1e)), closes [#531](https://github.com/rknightion/meraki-dashboard-exporter/issues/531)
* **metrics:** drop mutable name labels from numeric series, join via _info (MET-08) ([32dd2f6](https://github.com/rknightion/meraki-dashboard-exporter/commit/32dd2f662dc669000ee6a379a8382b7220f94c37)), closes [#534](https://github.com/rknightion/meraki-dashboard-exporter/issues/534)
* **metrics:** exporter self-resource memory/CPU gauges ([#277](https://github.com/rknightion/meraki-dashboard-exporter/issues/277)) ([6a8e5dc](https://github.com/rknightion/meraki-dashboard-exporter/commit/6a8e5dca02e6d97c1008882a94980919134e98d9))
* **metrics:** Phase-4 seam funnel — enum/label/group/sensor members ([ead1217](https://github.com/rknightion/meraki-dashboard-exporter/commit/ead121732bea1c48e30e925d110d7e0db9a82acf))
* **metrics:** Phase-4 wave 4A — in-scope area signal expansion ([13bf859](https://github.com/rknightion/meraki-dashboard-exporter/commit/13bf85954c4a80fd90b9f50a682fcfa8a6814821)), closes [#285](https://github.com/rknightion/meraki-dashboard-exporter/issues/285) [#286](https://github.com/rknightion/meraki-dashboard-exporter/issues/286) [#287](https://github.com/rknightion/meraki-dashboard-exporter/issues/287) [#288](https://github.com/rknightion/meraki-dashboard-exporter/issues/288) [#289](https://github.com/rknightion/meraki-dashboard-exporter/issues/289) [#290](https://github.com/rknightion/meraki-dashboard-exporter/issues/290) [#291](https://github.com/rknightion/meraki-dashboard-exporter/issues/291) [#292](https://github.com/rknightion/meraki-dashboard-exporter/issues/292) [#293](https://github.com/rknightion/meraki-dashboard-exporter/issues/293) [#294](https://github.com/rknightion/meraki-dashboard-exporter/issues/294) [#295](https://github.com/rknightion/meraki-dashboard-exporter/issues/295) [#296](https://github.com/rknightion/meraki-dashboard-exporter/issues/296) [#297](https://github.com/rknightion/meraki-dashboard-exporter/issues/297) [#298](https://github.com/rknightion/meraki-dashboard-exporter/issues/298) [#299](https://github.com/rknightion/meraki-dashboard-exporter/issues/299) [#300](https://github.com/rknightion/meraki-dashboard-exporter/issues/300) [#301](https://github.com/rknightion/meraki-dashboard-exporter/issues/301) [#302](https://github.com/rknightion/meraki-dashboard-exporter/issues/302) [#303](https://github.com/rknightion/meraki-dashboard-exporter/issues/303) [#304](https://github.com/rknightion/meraki-dashboard-exporter/issues/304) [#305](https://github.com/rknightion/meraki-dashboard-exporter/issues/305) [#306](https://github.com/rknightion/meraki-dashboard-exporter/issues/306) [#308](https://github.com/rknightion/meraki-dashboard-exporter/issues/308) [#611](https://github.com/rknightion/meraki-dashboard-exporter/issues/611) [#612](https://github.com/rknightion/meraki-dashboard-exporter/issues/612)
* **metrics:** Phase-4B feature metrics — signal/power/catalyst/eSIM/HA/uplink/Insight ([ae13759](https://github.com/rknightion/meraki-dashboard-exporter/commit/ae13759597ae93e460b906a3bfe1b05c459339bf)), closes [#324](https://github.com/rknightion/meraki-dashboard-exporter/issues/324) [#325](https://github.com/rknightion/meraki-dashboard-exporter/issues/325) [#326](https://github.com/rknightion/meraki-dashboard-exporter/issues/326) [#327](https://github.com/rknightion/meraki-dashboard-exporter/issues/327) [#328](https://github.com/rknightion/meraki-dashboard-exporter/issues/328) [#330](https://github.com/rknightion/meraki-dashboard-exporter/issues/330) [#613](https://github.com/rknightion/meraki-dashboard-exporter/issues/613)
* **ms:** surface port errors/warnings from existing port-status data ([79c4fc5](https://github.com/rknightion/meraki-dashboard-exporter/commit/79c4fc5c9d67a8d7e5e2530e8d0b80eb8eea194f)), closes [#245](https://github.com/rknightion/meraki-dashboard-exporter/issues/245)
* **mt:** add no2/o3/pm10 sensor metrics; share client for sensor reads ([86ced18](https://github.com/rknightion/meraki-dashboard-exporter/commit/86ced181da071305b9ef78048f1a2f5e34dd169f)), closes [#246](https://github.com/rknightion/meraki-dashboard-exporter/issues/246) [#249](https://github.com/rknightion/meraki-dashboard-exporter/issues/249)
* **mx:** populate MX_SECURITY_EVENTS_TOTAL from appliance security events ([4705139](https://github.com/rknightion/meraki-dashboard-exporter/commit/470513940d23a66037e4a6a92c56bf0ecbb9aa95)), closes [#244](https://github.com/rknightion/meraki-dashboard-exporter/issues/244)
* **org:** Early Access opt-in state metric + has_beta_api risk signal ([#278](https://github.com/rknightion/meraki-dashboard-exporter/issues/278), [#279](https://github.com/rknightion/meraki-dashboard-exporter/issues/279)) ([cd76d8d](https://github.com/rknightion/meraki-dashboard-exporter/commit/cd76d8d5f6f8f8b67c44d4361d97c91a1a611baa))
* **otel:** add DataLogEmitter — OTel log channel for per-entity data ([#622](https://github.com/rknightion/meraki-dashboard-exporter/issues/622) core) ([0528524](https://github.com/rknightion/meraki-dashboard-exporter/commit/05285241a392743c51bd2a57c046390096c78d6c))
* **otel:** optional OTLP metrics bridge + OTLP TLS/mTLS ([#339](https://github.com/rknightion/meraki-dashboard-exporter/issues/339), [#313](https://github.com/rknightion/meraki-dashboard-exporter/issues/313), [#314](https://github.com/rknightion/meraki-dashboard-exporter/issues/314)) ([2b9400c](https://github.com/rknightion/meraki-dashboard-exporter/commit/2b9400c61915e83153856995b338f3ebb6c4f01f))
* **otel:** OTel log producers + boundary doctrine ([#622](https://github.com/rknightion/meraki-dashboard-exporter/issues/622) fuller scope, [#323](https://github.com/rknightion/meraki-dashboard-exporter/issues/323)) ([c34a6cc](https://github.com/rknightion/meraki-dashboard-exporter/commit/c34a6cc8d906b4adca245a4efa0a5b3b332b9281))
* **scheduler:** [#617](https://github.com/rknightion/meraki-dashboard-exporter/issues/617) wave 0 — solver core, config, metrics seam & collector plumbing ([3e20f34](https://github.com/rknightion/meraki-dashboard-exporter/commit/3e20f3423fc8ccb9afe6d113c80709971edae182))
* **scheduler:** [#617](https://github.com/rknightion/meraki-dashboard-exporter/issues/617) wave 1 — AIMD feedback, OrgShape, manager & app integration ([3071792](https://github.com/rknightion/meraki-dashboard-exporter/commit/30717924aad2093a6ce2aa646f28001f9c3c9ab3))
* **scheduler:** [#617](https://github.com/rknightion/meraki-dashboard-exporter/issues/617) wave 2 — endpoint-group gating across all fetch sites ([2cb500d](https://github.com/rknightion/meraki-dashboard-exporter/commit/2cb500dfd8ac9b7f52729f3f17e8fd9a21a604fb)), closes [#541](https://github.com/rknightion/meraki-dashboard-exporter/issues/541) [#552](https://github.com/rknightion/meraki-dashboard-exporter/issues/552)
* **scheduler:** [#623](https://github.com/rknightion/meraki-dashboard-exporter/issues/623) enabled_fn auto-disable + [#624](https://github.com/rknightion/meraki-dashboard-exporter/issues/624) Catalyst gate; Phase-4B seam ([907aa24](https://github.com/rknightion/meraki-dashboard-exporter/commit/907aa245fab9cff47fc732508dcbd94a6c4695f5))
* **scheduler:** de-tier the dispatch layer — per-collector group-clocked loops ([cc76452](https://github.com/rknightion/meraki-dashboard-exporter/commit/cc76452a7bbe73dc1be174f4113ea6afc26ec0da)), closes [#631](https://github.com/rknightion/meraki-dashboard-exporter/issues/631) [#632](https://github.com/rknightion/meraki-dashboard-exporter/issues/632) [#633](https://github.com/rknightion/meraki-dashboard-exporter/issues/633) [#634](https://github.com/rknightion/meraki-dashboard-exporter/issues/634) [#635](https://github.com/rknightion/meraki-dashboard-exporter/issues/635)
* **scheduler:** register Phase-4 device-family endpoint groups ([52b39d7](https://github.com/rknightion/meraki-dashboard-exporter/commit/52b39d7a46e5d7d2adeaa7ce9560bc00249632a0))
* **web:** endpoint exposure hardening, /status enrichment & webhook safety ([f2675a9](https://github.com/rknightion/meraki-dashboard-exporter/commit/f2675a9d7f8c9b1fb6da7d0a600df0c9ccd76b91)), closes [#311](https://github.com/rknightion/meraki-dashboard-exporter/issues/311) [#312](https://github.com/rknightion/meraki-dashboard-exporter/issues/312) [#317](https://github.com/rknightion/meraki-dashboard-exporter/issues/317) [#558](https://github.com/rknightion/meraki-dashboard-exporter/issues/558) [#561](https://github.com/rknightion/meraki-dashboard-exporter/issues/561)
* **webhook:** accelerate device-down detection via webhook events ([#614](https://github.com/rknightion/meraki-dashboard-exporter/issues/614)) ([5b24890](https://github.com/rknightion/meraki-dashboard-exporter/commit/5b24890edffdca18f7b6320633bf970777ddbca5))


### Bug Fixes

* **alerts:** bound AlertsCollector fan-out with process_in_batches_with_errors ([b27c276](https://github.com/rknightion/meraki-dashboard-exporter/commit/b27c27630ca247bb0c09701c6efcdc377169cc88)), closes [#248](https://github.com/rknightion/meraki-dashboard-exporter/issues/248)
* **alerts:** bucket unknown alert severities as "other" instead of dropping them ([28eaf9c](https://github.com/rknightion/meraki-dashboard-exporter/commit/28eaf9cf0d1165c9c35d7330780e50a8e1b98f21)), closes [#524](https://github.com/rknightion/meraki-dashboard-exporter/issues/524)
* **apidrift:** demote submodel-vs-bare-object conformance mismatch to INFO ([f9e4316](https://github.com/rknightion/meraki-dashboard-exporter/commit/f9e4316c04f308e77bd71e206262a5b7a1d0679b)), closes [#508](https://github.com/rknightion/meraki-dashboard-exporter/issues/508)
* **apidrift:** mark nested sub-objects __meraki_derived__ (unmapped=0) and surface beta-spec blind spot ([57455d8](https://github.com/rknightion/meraki-dashboard-exporter/commit/57455d8731e80faa63753689ad88df8a6761586d)), closes [#609](https://github.com/rknightion/meraki-dashboard-exporter/issues/609) [#283](https://github.com/rknightion/meraki-dashboard-exporter/issues/283)
* **api:** remove dead AsyncMerakiClient._request wrapper and api_duration_seconds ([836a6f3](https://github.com/rknightion/meraki-dashboard-exporter/commit/836a6f3d3f38d57efc8b43ece52a67227fc4f463)), closes [#344](https://github.com/rknightion/meraki-dashboard-exporter/issues/344)
* **app:** cap webhook body, offload registry iteration, bound cardinality, track wait task ([6420c6c](https://github.com/rknightion/meraki-dashboard-exporter/commit/6420c6c00ba94e42eaaf0454e3933da9884c6a9e)), closes [#480](https://github.com/rknightion/meraki-dashboard-exporter/issues/480) [#481](https://github.com/rknightion/meraki-dashboard-exporter/issues/481) [#482](https://github.com/rknightion/meraki-dashboard-exporter/issues/482) [#483](https://github.com/rknightion/meraki-dashboard-exporter/issues/483) [#484](https://github.com/rknightion/meraki-dashboard-exporter/issues/484)
* **build:** correct Makefile docker targets and install-hooks ([6d0b538](https://github.com/rknightion/meraki-dashboard-exporter/commit/6d0b53870cd51f3d223bc16c900de4db481ca90b)), closes [#371](https://github.com/rknightion/meraki-dashboard-exporter/issues/371) [#372](https://github.com/rknightion/meraki-dashboard-exporter/issues/372) [#373](https://github.com/rknightion/meraki-dashboard-exporter/issues/373) [#374](https://github.com/rknightion/meraki-dashboard-exporter/issues/374)
* **chart:** point readinessProbe at /ready instead of /health ([8639c1b](https://github.com/rknightion/meraki-dashboard-exporter/commit/8639c1bf2f33c72b65ec248e9b1e62a9e4d34407)), closes [#243](https://github.com/rknightion/meraki-dashboard-exporter/issues/243)
* **chart:** wire the chart-managed API key secret into the Deployment ([e47a7cc](https://github.com/rknightion/meraki-dashboard-exporter/commit/e47a7cc1c16177b4ae3c2d64fe37743afb22692a))
* **clients:** cap application-usage client-ID batch at 100 to avoid URL-length/414 risk ([8889eb3](https://github.com/rknightion/meraki-dashboard-exporter/commit/8889eb30fb1aa77194a6faef6d612f55615eafbd)), closes [#525](https://github.com/rknightion/meraki-dashboard-exporter/issues/525)
* **clients:** float usage type, paced signal-quality fan-out, demote per-network logs ([10c9d87](https://github.com/rknightion/meraki-dashboard-exporter/commit/10c9d8753c0adf774bd0490205ff183d3c0a0a89)), closes [#492](https://github.com/rknightion/meraki-dashboard-exporter/issues/492) [#493](https://github.com/rknightion/meraki-dashboard-exporter/issues/493) [#494](https://github.com/rknightion/meraki-dashboard-exporter/issues/494)
* **cli:** repair first-run missing-API-key error path and --help env vars ([dff23c8](https://github.com/rknightion/meraki-dashboard-exporter/commit/dff23c8245a775effa657bfc98bd17fb62bc6b11)), closes [#242](https://github.com/rknightion/meraki-dashboard-exporter/issues/242)
* **collectors:** gate non-org collectors on OrgHealthTracker backoff ([67cd893](https://github.com/rknightion/meraki-dashboard-exporter/commit/67cd89384900411a74bdada02910bafb26f86187)), closes [#506](https://github.com/rknightion/meraki-dashboard-exporter/issues/506)
* **collectors:** increment collector_errors_total on tolerated swallow paths ([#511](https://github.com/rknightion/meraki-dashboard-exporter/issues/511)) ([b6bcaec](https://github.com/rknightion/meraki-dashboard-exporter/commit/b6bcaec41b2a2e25655bbed68e47e3aab03d0f3a))
* **collectors:** licensing/config correctness + drop deprecated strong-passwords metric ([43bf9f8](https://github.com/rknightion/meraki-dashboard-exporter/commit/43bf9f8596f6bba4eb04d47b17e7af8f09e014c2)), closes [#513](https://github.com/rknightion/meraki-dashboard-exporter/issues/513) [#516](https://github.com/rknightion/meraki-dashboard-exporter/issues/516) [#519](https://github.com/rknightion/meraki-dashboard-exporter/issues/519) [#523](https://github.com/rknightion/meraki-dashboard-exporter/issues/523)
* **config:** bug-bash lane — startup summary, dead config, expiration, bounded concurrency, response validation ([3687573](https://github.com/rknightion/meraki-dashboard-exporter/commit/3687573de884e797afd2310e305b150e02ff5cd7)), closes [#455](https://github.com/rknightion/meraki-dashboard-exporter/issues/455) [#456](https://github.com/rknightion/meraki-dashboard-exporter/issues/456) [#457](https://github.com/rknightion/meraki-dashboard-exporter/issues/457) [#458](https://github.com/rknightion/meraki-dashboard-exporter/issues/458) [#459](https://github.com/rknightion/meraki-dashboard-exporter/issues/459) [#460](https://github.com/rknightion/meraki-dashboard-exporter/issues/460) [#461](https://github.com/rknightion/meraki-dashboard-exporter/issues/461)
* **core:** dedicated DNS executor, None-label coalescing, cache copies, metric-name enums ([036bc6d](https://github.com/rknightion/meraki-dashboard-exporter/commit/036bc6dd7e01d5d10def2a91e30aa1d5db1328fd)), closes [#499](https://github.com/rknightion/meraki-dashboard-exporter/issues/499) [#500](https://github.com/rknightion/meraki-dashboard-exporter/issues/500) [#501](https://github.com/rknightion/meraki-dashboard-exporter/issues/501) [#502](https://github.com/rknightion/meraki-dashboard-exporter/issues/502)
* **core:** implement real Prometheus series removal in MetricExpirationManager ([85c28ca](https://github.com/rknightion/meraki-dashboard-exporter/commit/85c28ca4fdff1cac6474e5ff903eb68bd2ec56a5)), closes [#334](https://github.com/rknightion/meraki-dashboard-exporter/issues/334)
* **core:** make OrgHealthTracker backoff aware of device/network failure domains (multi-writer) ([08587ff](https://github.com/rknightion/meraki-dashboard-exporter/commit/08587ffbee0a019fc7910162f7ef1b5c0ffe5d5f)), closes [#547](https://github.com/rknightion/meraki-dashboard-exporter/issues/547)
* **core:** per-family cardinality budgets — alarm on breach, stop deleting live series ([cda95ba](https://github.com/rknightion/meraki-dashboard-exporter/commit/cda95ba070c29ff73530c312fccc9b147d22e21b)), closes [#540](https://github.com/rknightion/meraki-dashboard-exporter/issues/540) [#554](https://github.com/rknightion/meraki-dashboard-exporter/issues/554) [#309](https://github.com/rknightion/meraki-dashboard-exporter/issues/309)
* **core:** reapply NetworkFilter in api_helpers._fetch_devices_direct and unify product_types filtering ([1aadae6](https://github.com/rknightion/meraki-dashboard-exporter/commit/1aadae6441b95d620ee646a9b89e81cc69d7dbd8)), closes [#520](https://github.com/rknightion/meraki-dashboard-exporter/issues/520)
* **core:** single 429-retry owner, bounded Retry-After, sized SDK executor & per-fetch deadlines ([4332161](https://github.com/rknightion/meraki-dashboard-exporter/commit/433216157bde63d4cdae30ce5fc1d161483ae5c6)), closes [#545](https://github.com/rknightion/meraki-dashboard-exporter/issues/545) [#544](https://github.com/rknightion/meraki-dashboard-exporter/issues/544) [#546](https://github.com/rknightion/meraki-dashboard-exporter/issues/546)
* **core:** surface per-item batch failures in collector_errors_total ([#621](https://github.com/rknightion/meraki-dashboard-exporter/issues/621)) ([a382d54](https://github.com/rknightion/meraki-dashboard-exporter/commit/a382d547263d17086bcf7184bb4ad3cb07993731))
* **core:** treat "collected nothing" as a collection failure so health signals are honest (RES-01) ([61c4bb1](https://github.com/rknightion/meraki-dashboard-exporter/commit/61c4bb1a5ed46d129d216b6fd4efbc6c28064824)), closes [#509](https://github.com/rknightion/meraki-dashboard-exporter/issues/509)
* **core:** validate direct fetchers, capture task-group exceptions, status-aware 404 ([486360f](https://github.com/rknightion/meraki-dashboard-exporter/commit/486360f4cbbb509a5417a3bb6bf0210f831dff98)), closes [#488](https://github.com/rknightion/meraki-dashboard-exporter/issues/488) [#489](https://github.com/rknightion/meraki-dashboard-exporter/issues/489) [#490](https://github.com/rknightion/meraki-dashboard-exporter/issues/490) [#491](https://github.com/rknightion/meraki-dashboard-exporter/issues/491)
* **data-logs:** decouple signal-quality from packet loss; surface emit counters on /status ([d6a8b8c](https://github.com/rknightion/meraki-dashboard-exporter/commit/d6a8b8cb456e1e70830025d79bf696da6704fa09)), closes [#637](https://github.com/rknightion/meraki-dashboard-exporter/issues/637) [#639](https://github.com/rknightion/meraki-dashboard-exporter/issues/639)
* **deploy:** bug-bash lane — Helm chart, Dockerfile, and CI hardening ([fdea149](https://github.com/rknightion/meraki-dashboard-exporter/commit/fdea149dfd32f8473b06a7425d700a7a6527c5fe)), closes [#441](https://github.com/rknightion/meraki-dashboard-exporter/issues/441) [#442](https://github.com/rknightion/meraki-dashboard-exporter/issues/442) [#443](https://github.com/rknightion/meraki-dashboard-exporter/issues/443) [#444](https://github.com/rknightion/meraki-dashboard-exporter/issues/444) [#445](https://github.com/rknightion/meraki-dashboard-exporter/issues/445) [#446](https://github.com/rknightion/meraki-dashboard-exporter/issues/446) [#447](https://github.com/rknightion/meraki-dashboard-exporter/issues/447) [#448](https://github.com/rknightion/meraki-dashboard-exporter/issues/448) [#449](https://github.com/rknightion/meraki-dashboard-exporter/issues/449)
* **deps:** update dependency meraki to v3.3.0 ([#380](https://github.com/rknightion/meraki-dashboard-exporter/issues/380)) ([5472d84](https://github.com/rknightion/meraki-dashboard-exporter/commit/5472d841c141bc95a066a6cca487751003a4d334))
* **devices:** paginate org memory-usage fetch so all devices are covered ([0e1508d](https://github.com/rknightion/meraki-dashboard-exporter/commit/0e1508d67ae930456c20c204277a16747e7cd65a)), closes [#504](https://github.com/rknightion/meraki-dashboard-exporter/issues/504)
* **devices:** seam pass — Catalyst MS gating, honest gauge names, PSU model label ([bee1402](https://github.com/rknightion/meraki-dashboard-exporter/commit/bee14023fe2e6ba28434c1f9c2d8bd8b5512acfa)), closes [#426](https://github.com/rknightion/meraki-dashboard-exporter/issues/426) [#424](https://github.com/rknightion/meraki-dashboard-exporter/issues/424) [#425](https://github.com/rknightion/meraki-dashboard-exporter/issues/425)
* **devices:** stop per-org _metrics.clear() wiping other orgs' series ([0710ef7](https://github.com/rknightion/meraki-dashboard-exporter/commit/0710ef7b7116d9322bd194cfb294ee335e2449ab)), closes [#336](https://github.com/rknightion/meraki-dashboard-exporter/issues/336) [#337](https://github.com/rknightion/meraki-dashboard-exporter/issues/337) [#338](https://github.com/rknightion/meraki-dashboard-exporter/issues/338)
* **docs:** bug-bash lane — document network-filter config; reconcile stale MT-only warning ([df78af1](https://github.com/rknightion/meraki-dashboard-exporter/commit/df78af1c237386a4c66841e4d42c90ec35f941e9)), closes [#450](https://github.com/rknightion/meraki-dashboard-exporter/issues/450) [#451](https://github.com/rknightion/meraki-dashboard-exporter/issues/451)
* **metrics:** rename mistyped exporter self-metrics (MET-06) ([167b6ef](https://github.com/rknightion/meraki-dashboard-exporter/commit/167b6ef5d66e5ee97387e7e907f265e4f012b2dd)), closes [#532](https://github.com/rknightion/meraki-dashboard-exporter/issues/532)
* **mr:** paginate/parse MR performance + honest SSID/air-marshal metrics ([fa62d97](https://github.com/rknightion/meraki-dashboard-exporter/commit/fa62d97a4fa20fb20ca5bb88e6e1a69f8f019753)), closes [#399](https://github.com/rknightion/meraki-dashboard-exporter/issues/399) [#400](https://github.com/rknightion/meraki-dashboard-exporter/issues/400) [#401](https://github.com/rknightion/meraki-dashboard-exporter/issues/401) [#402](https://github.com/rknightion/meraki-dashboard-exporter/issues/402) [#403](https://github.com/rknightion/meraki-dashboard-exporter/issues/403) [#404](https://github.com/rknightion/meraki-dashboard-exporter/issues/404) [#405](https://github.com/rknightion/meraki-dashboard-exporter/issues/405) [#406](https://github.com/rknightion/meraki-dashboard-exporter/issues/406) [#407](https://github.com/rknightion/meraki-dashboard-exporter/issues/407)
* **ms:** MS port metric expiry, STP hygiene/cadence, real stack roles ([ba86643](https://github.com/rknightion/meraki-dashboard-exporter/commit/ba86643445201329d61a698a6e4421deedef76c0)), closes [#415](https://github.com/rknightion/meraki-dashboard-exporter/issues/415) [#416](https://github.com/rknightion/meraki-dashboard-exporter/issues/416) [#417](https://github.com/rknightion/meraki-dashboard-exporter/issues/417) [#418](https://github.com/rknightion/meraki-dashboard-exporter/issues/418) [#419](https://github.com/rknightion/meraki-dashboard-exporter/issues/419) [#420](https://github.com/rknightion/meraki-dashboard-exporter/issues/420)
* **mt:** NetworkFilter + expiration + inventory-cache the FAST sensor path ([c9d932c](https://github.com/rknightion/meraki-dashboard-exporter/commit/c9d932c2e6ef35f1117ea1aa0bbee5c27f2c2e63)), closes [#427](https://github.com/rknightion/meraki-dashboard-exporter/issues/427) [#428](https://github.com/rknightion/meraki-dashboard-exporter/issues/428) [#429](https://github.com/rknightion/meraki-dashboard-exporter/issues/429) [#430](https://github.com/rknightion/meraki-dashboard-exporter/issues/430) [#431](https://github.com/rknightion/meraki-dashboard-exporter/issues/431) [#432](https://github.com/rknightion/meraki-dashboard-exporter/issues/432) [#433](https://github.com/rknightion/meraki-dashboard-exporter/issues/433)
* **mv:** correct zone-name join, drop "None" labels, throttle static calls ([3543ccb](https://github.com/rknightion/meraki-dashboard-exporter/commit/3543ccbf4af7639afcb888874ac4996460a61fd3)), closes [#434](https://github.com/rknightion/meraki-dashboard-exporter/issues/434) [#435](https://github.com/rknightion/meraki-dashboard-exporter/issues/435) [#436](https://github.com/rknightion/meraki-dashboard-exporter/issues/436)
* **mx:** aggregate uplink loss/latency per uplink (max across destinations) instead of last-write-wins ([74ed0cb](https://github.com/rknightion/meraki-dashboard-exporter/commit/74ed0cb02bd5c28fceb9a6225535a194396653a2)), closes [#517](https://github.com/rknightion/meraki-dashboard-exporter/issues/517)
* **mx:** drop dead VPN metrics, gate perf/firewall calls, paginate sec-events ([fc2bfaa](https://github.com/rknightion/meraki-dashboard-exporter/commit/fc2bfaa63c95cf2ec2182fe8ce84e3f44f4e4d4f)), closes [#410](https://github.com/rknightion/meraki-dashboard-exporter/issues/410) [#411](https://github.com/rknightion/meraki-dashboard-exporter/issues/411) [#412](https://github.com/rknightion/meraki-dashboard-exporter/issues/412) [#413](https://github.com/rknightion/meraki-dashboard-exporter/issues/413) [#414](https://github.com/rknightion/meraki-dashboard-exporter/issues/414)
* **mx:** pass explicit timespan=1800 to getDeviceAppliancePerformance for deterministic score ([b9e2257](https://github.com/rknightion/meraki-dashboard-exporter/commit/b9e2257094c61250a3e988b021feeae381200cff)), closes [#521](https://github.com/rknightion/meraki-dashboard-exporter/issues/521)
* **mx:** treat null getDeviceAppliancePerformance as "no score" not an error ([ab5ab6f](https://github.com/rknightion/meraki-dashboard-exporter/commit/ab5ab6f94f990a5831c4ffe0614c6d5e21c4c036)), closes [#642](https://github.com/rknightion/meraki-dashboard-exporter/issues/642)
* **mx:** widen VPN stats timespan 300s-&gt;900s so summaries reliably populate ([dbbc72f](https://github.com/rknightion/meraki-dashboard-exporter/commit/dbbc72fe31d80623ef6f1f43319fce8fcf697484)), closes [#527](https://github.com/rknightion/meraki-dashboard-exporter/issues/527)
* **network-health:** bug-bash lane — bluetooth zeroing, RF util pinning, data-rate units, phantom failures field ([40e3130](https://github.com/rknightion/meraki-dashboard-exporter/commit/40e313097b6a70087e97fbd279f681d666d179c2)), closes [#437](https://github.com/rknightion/meraki-dashboard-exporter/issues/437) [#438](https://github.com/rknightion/meraki-dashboard-exporter/issues/438) [#439](https://github.com/rknightion/meraki-dashboard-exporter/issues/439) [#440](https://github.com/rknightion/meraki-dashboard-exporter/issues/440)
* **network-health:** read live snake_case non_wifi + end_ts in channel utilization ([6b73c46](https://github.com/rknightion/meraki-dashboard-exporter/commit/6b73c461f4e6a00e9c7582532be4aa93e350daf6)), closes [#512](https://github.com/rknightion/meraki-dashboard-exporter/issues/512)
* **observability:** correct collect_packet_loss API-call endpoint label ([4c15bff](https://github.com/rknightion/meraki-dashboard-exporter/commit/4c15bffdcb2afd5d89b2e9eebc39143d6630be11)), closes [#342](https://github.com/rknightion/meraki-dashboard-exporter/issues/342)
* **observability:** real /status API totals, org-scoped rate limiting, OTLP TLS, real version ([009da56](https://github.com/rknightion/meraki-dashboard-exporter/commit/009da5605d8af8f64269dde4b50e2c8fd16bc315)), closes [#495](https://github.com/rknightion/meraki-dashboard-exporter/issues/495) [#496](https://github.com/rknightion/meraki-dashboard-exporter/issues/496) [#497](https://github.com/rknightion/meraki-dashboard-exporter/issues/497) [#498](https://github.com/rknightion/meraki-dashboard-exporter/issues/498)
* **observability:** remove dead self-metrics and stop inventory series leaks ([f4add56](https://github.com/rknightion/meraki-dashboard-exporter/commit/f4add56513a3e7ecad5526f67490123eea032d56)), closes [#348](https://github.com/rknightion/meraki-dashboard-exporter/issues/348) [#349](https://github.com/rknightion/meraki-dashboard-exporter/issues/349) [#350](https://github.com/rknightion/meraki-dashboard-exporter/issues/350)
* **observability:** remove frozen success-age gauge and dead collection-wait histogram ([cff7ff9](https://github.com/rknightion/meraki-dashboard-exporter/commit/cff7ff935b5ad81fdc718a2da1ea65fa8481135b)), closes [#346](https://github.com/rknightion/meraki-dashboard-exporter/issues/346) [#347](https://github.com/rknightion/meraki-dashboard-exporter/issues/347)
* **observability:** remove phantom pre-initialized zero-forever self-metric series ([57181fe](https://github.com/rknightion/meraki-dashboard-exporter/commit/57181febb0fe5fb0a6ee181beead02091cd3ce5c)), closes [#345](https://github.com/rknightion/meraki-dashboard-exporter/issues/345)
* **observability:** stop counting inventory cache hits as API calls ([246d3e7](https://github.com/rknightion/meraki-dashboard-exporter/commit/246d3e72f48aa723fe601fd4659f1f07a80c0dfd)), closes [#341](https://github.com/rknightion/meraki-dashboard-exporter/issues/341)
* **observability:** stop double-counting collector API calls ([fc8c9c2](https://github.com/rknightion/meraki-dashboard-exporter/commit/fc8c9c2daa8fa6c68b7ef5e62b9ae6815a1a6ea8)), closes [#340](https://github.com/rknightion/meraki-dashboard-exporter/issues/340)
* **ops:** bug-bash app-code — liveness dead-man switch, startup discovery, readiness, endpoint auth, smoothing clamp ([effe4a8](https://github.com/rknightion/meraki-dashboard-exporter/commit/effe4a832d61cae7b3f01585df59807c3e237b43)), closes [#474](https://github.com/rknightion/meraki-dashboard-exporter/issues/474) [#475](https://github.com/rknightion/meraki-dashboard-exporter/issues/475) [#476](https://github.com/rknightion/meraki-dashboard-exporter/issues/476) [#477](https://github.com/rknightion/meraki-dashboard-exporter/issues/477) [#478](https://github.com/rknightion/meraki-dashboard-exporter/issues/478)
* **org:** bug-bash follow-ups — surface isolated sub-collector failures + filter alert gauges ([960e336](https://github.com/rknightion/meraki-dashboard-exporter/commit/960e33697d08e6a045161daa35fc788445c858b2)), closes [#408](https://github.com/rknightion/meraki-dashboard-exporter/issues/408) [#409](https://github.com/rknightion/meraki-dashboard-exporter/issues/409)
* **org:** close org-collector correctness gaps (NetworkFilter, expiry, undercounts) ([6410fa6](https://github.com/rknightion/meraki-dashboard-exporter/commit/6410fa601597934e9a3c7153997b46e4819ebf56)), closes [#381](https://github.com/rknightion/meraki-dashboard-exporter/issues/381) [#382](https://github.com/rknightion/meraki-dashboard-exporter/issues/382) [#383](https://github.com/rknightion/meraki-dashboard-exporter/issues/383) [#384](https://github.com/rknightion/meraki-dashboard-exporter/issues/384) [#385](https://github.com/rknightion/meraki-dashboard-exporter/issues/385) [#386](https://github.com/rknightion/meraki-dashboard-exporter/issues/386) [#387](https://github.com/rknightion/meraki-dashboard-exporter/issues/387) [#388](https://github.com/rknightion/meraki-dashboard-exporter/issues/388) [#389](https://github.com/rknightion/meraki-dashboard-exporter/issues/389) [#390](https://github.com/rknightion/meraki-dashboard-exporter/issues/390) [#391](https://github.com/rknightion/meraki-dashboard-exporter/issues/391) [#392](https://github.com/rknightion/meraki-dashboard-exporter/issues/392) [#393](https://github.com/rknightion/meraki-dashboard-exporter/issues/393) [#394](https://github.com/rknightion/meraki-dashboard-exporter/issues/394) [#395](https://github.com/rknightion/meraki-dashboard-exporter/issues/395) [#396](https://github.com/rknightion/meraki-dashboard-exporter/issues/396) [#397](https://github.com/rknightion/meraki-dashboard-exporter/issues/397) [#398](https://github.com/rknightion/meraki-dashboard-exporter/issues/398)
* **org:** route device-count gauges through _set_metric so stale combos expire ([d5ec85b](https://github.com/rknightion/meraki-dashboard-exporter/commit/d5ec85b4769e911dfdf30168f050084836643f33)), closes [#335](https://github.com/rknightion/meraki-dashboard-exporter/issues/335)
* **otel:** attribute collector/org spans + bubble collector errors to root span ([a9f075b](https://github.com/rknightion/meraki-dashboard-exporter/commit/a9f075b99895c6f661905ce77f2c2bed693b4193)), closes [#645](https://github.com/rknightion/meraki-dashboard-exporter/issues/645) [#646](https://github.com/rknightion/meraki-dashboard-exporter/issues/646) [#647](https://github.com/rknightion/meraki-dashboard-exporter/issues/647) [#648](https://github.com/rknightion/meraki-dashboard-exporter/issues/648)
* **otel:** use dynamic package version for service.version ([640dafe](https://github.com/rknightion/meraki-dashboard-exporter/commit/640dafebca7858bcb94744b16c317682e4a6e335)), closes [#247](https://github.com/rknightion/meraki-dashboard-exporter/issues/247)
* **otel:** use supported response_hook for requests span enrichment ([96988f3](https://github.com/rknightion/meraki-dashboard-exporter/commit/96988f3a90e45f21f72aa73aaaa7e1528ee8a6a1)), closes [#343](https://github.com/rknightion/meraki-dashboard-exporter/issues/343)
* **ratelimit:** route the remaining un-throttled SDK calls through OrgRateLimiter ([#270](https://github.com/rknightion/meraki-dashboard-exporter/issues/270)) ([30b0c3b](https://github.com/rknightion/meraki-dashboard-exporter/commit/30b0c3b6b557295c30815148fc20cbb6bb384540))
* **scheduler,collectors:** live-verify frozen scheduler assumptions ([#630](https://github.com/rknightion/meraki-dashboard-exporter/issues/630)) ([4514bf9](https://github.com/rknightion/meraki-dashboard-exporter/commit/4514bf99a96bf7c47d413d992fa2ce4297e63eea))
* **scheduler:** mark_ran fires only on ≥1 successful fetch per group ([#629](https://github.com/rknightion/meraki-dashboard-exporter/issues/629)) ([55dd4e5](https://github.com/rknightion/meraki-dashboard-exporter/commit/55dd4e5df12fb792b79b33f0688c4b66a12df345))
* **tests:** correct shared test-helper bugs masking real behaviour ([a583c19](https://github.com/rknightion/meraki-dashboard-exporter/commit/a583c19e062996cd25eb84e7ee40da1db4b21854)), closes [#375](https://github.com/rknightion/meraki-dashboard-exporter/issues/375) [#376](https://github.com/rknightion/meraki-dashboard-exporter/issues/376) [#377](https://github.com/rknightion/meraki-dashboard-exporter/issues/377) [#378](https://github.com/rknightion/meraki-dashboard-exporter/issues/378) [#379](https://github.com/rknightion/meraki-dashboard-exporter/issues/379)
* **webhook:** constant-time secret, bounded failure labels, no secret in logs ([451bc6b](https://github.com/rknightion/meraki-dashboard-exporter/commit/451bc6b3b68c058badd8714fd37297efad291573)), closes [#485](https://github.com/rknightion/meraki-dashboard-exporter/issues/485) [#486](https://github.com/rknightion/meraki-dashboard-exporter/issues/486) [#487](https://github.com/rknightion/meraki-dashboard-exporter/issues/487)


### Performance Improvements

* **collectors:** raise perPage to endpoint maxima on paginated fetchers ([#548](https://github.com/rknightion/meraki-dashboard-exporter/issues/548)) ([fdd9f52](https://github.com/rknightion/meraki-dashboard-exporter/commit/fdd9f5247dddc73bba0b18865fa1ae1f83b19548))
* **ms:** bug-bash follow-ups — org-wide port usage/PoE, real STP serials, stack metric expiration ([7454948](https://github.com/rknightion/meraki-dashboard-exporter/commit/7454948e7a4d0e080201058473f7de504cb1f48f)), closes [#421](https://github.com/rknightion/meraki-dashboard-exporter/issues/421) [#422](https://github.com/rknightion/meraki-dashboard-exporter/issues/422) [#423](https://github.com/rknightion/meraki-dashboard-exporter/issues/423)
* **mt:** route MT sensor readings through the rate limiter + drop all-serials param ([#553](https://github.com/rknightion/meraki-dashboard-exporter/issues/553)) ([55440da](https://github.com/rknightion/meraki-dashboard-exporter/commit/55440da5f21876d8bc8c92fe7fb8b6e7d81ca632))
* **network-health:** request fields=avg on latency-stats fetchers to skip unused rawDistribution ([8f74757](https://github.com/rknightion/meraki-dashboard-exporter/commit/8f74757a2bc9b9bd03c3307c1d1297834a9f00cd)), closes [#555](https://github.com/rknightion/meraki-dashboard-exporter/issues/555)
* **scheduler:** skip smoothing on initial collection + derive liveness from fastest tier ([5450e0a](https://github.com/rknightion/meraki-dashboard-exporter/commit/5450e0abd5e5461b6d2a28bcc64a99221d5e6a9d)), closes [#591](https://github.com/rknightion/meraki-dashboard-exporter/issues/591) [#596](https://github.com/rknightion/meraki-dashboard-exporter/issues/596)


### Code Refactoring

* **app:** remove dead tier-loop 10-consecutive-failure kill switch ([57f79bb](https://github.com/rknightion/meraki-dashboard-exporter/commit/57f79bb81bdc6c57d98d741c20e1f9fd4987cf5e)), closes [#528](https://github.com/rknightion/meraki-dashboard-exporter/issues/528)
* **collectors:** remove dead WebhookMetricsCollector and its unused metric enums ([640b589](https://github.com/rknightion/meraki-dashboard-exporter/commit/640b589fb5799092836cef0e3b80508d7e8b9f88)), closes [#530](https://github.com/rknightion/meraki-dashboard-exporter/issues/530)
* **core:** delete 8 dead *MetricName enum members (MET-11) ([4410df4](https://github.com/rknightion/meraki-dashboard-exporter/commit/4410df420cede840e0dd696947c37a67dc4f7be0)), closes [#538](https://github.com/rknightion/meraki-dashboard-exporter/issues/538)
* **core:** delete dead utility code ([24bacf3](https://github.com/rknightion/meraki-dashboard-exporter/commit/24bacf3d10e5c90c21e76c1793847fb4d887a7dd)), closes [#507](https://github.com/rknightion/meraki-dashboard-exporter/issues/507)
* **devices:** bug-bash F-023 — validate MX/MT fetcher responses via Pydantic domain models ([088f3fd](https://github.com/rknightion/meraki-dashboard-exporter/commit/088f3fdcc243d4c6cb6fa9f0bbd348531b4193fe)), closes [#462](https://github.com/rknightion/meraki-dashboard-exporter/issues/462) [#459](https://github.com/rknightion/meraki-dashboard-exporter/issues/459)
* **devices:** validate MG/MS-power/MX-uplink-health/MV rows via Pydantic models ([6f18706](https://github.com/rknightion/meraki-dashboard-exporter/commit/6f1870603fa4cb07b5fa6aa802ff6c64ddc9f36a)), closes [#503](https://github.com/rknightion/meraki-dashboard-exporter/issues/503)
* **inventory:** delete dead set_ttl_for_tier; paginate getOrganizations ([567149c](https://github.com/rknightion/meraki-dashboard-exporter/commit/567149c595640ffd30445ff36cc5f866d5d83d2d)), closes [#275](https://github.com/rknightion/meraki-dashboard-exporter/issues/275) [#557](https://github.com/rknightion/meraki-dashboard-exporter/issues/557)


### Documentation

* add roadmap-task workflow to CLAUDE.md; drop superseded planning docs ([935f66b](https://github.com/rknightion/meraki-dashboard-exporter/commit/935f66b70fc836a88dcdecdfa881fe677559b8a1))
* add upgrading + FAQ pages, wire nav, de-nav internal api-call-audit ([9e2dd45](https://github.com/rknightion/meraki-dashboard-exporter/commit/9e2dd45e375bf0cdb21ea1d2c5ad7412965e7916)), closes [#571](https://github.com/rknightion/meraki-dashboard-exporter/issues/571) [#575](https://github.com/rknightion/meraki-dashboard-exporter/issues/575) [#577](https://github.com/rknightion/meraki-dashboard-exporter/issues/577)
* add v1-readiness evidence pack backing issues [#508](https://github.com/rknightion/meraki-dashboard-exporter/issues/508)–[#617](https://github.com/rknightion/meraki-dashboard-exporter/issues/617) ([8f3168a](https://github.com/rknightion/meraki-dashboard-exporter/commit/8f3168ad7cffa84a5b664c9351eeff662b8ad76b))
* audit and refresh CLAUDE.md files repo-wide ([719609f](https://github.com/rknightion/meraki-dashboard-exporter/commit/719609f295cc754a4bee51354ea8fcef72550187))
* CLAUDE.md accuracy sweep + durable wave workflow + dashboards context ([f08cd69](https://github.com/rknightion/meraki-dashboard-exporter/commit/f08cd6946b989586675115edc4c3033836f783aa))
* **claude:** refresh stale CLAUDE.md/AGENTS.md rosters and claims ([24db96d](https://github.com/rknightion/meraki-dashboard-exporter/commit/24db96de79815f5980eda01127270804855f0b53)), closes [#361](https://github.com/rknightion/meraki-dashboard-exporter/issues/361) [#362](https://github.com/rknightion/meraki-dashboard-exporter/issues/362) [#363](https://github.com/rknightion/meraki-dashboard-exporter/issues/363) [#364](https://github.com/rknightion/meraki-dashboard-exporter/issues/364) [#365](https://github.com/rknightion/meraki-dashboard-exporter/issues/365) [#366](https://github.com/rknightion/meraki-dashboard-exporter/issues/366) [#367](https://github.com/rknightion/meraki-dashboard-exporter/issues/367) [#368](https://github.com/rknightion/meraki-dashboard-exporter/issues/368) [#369](https://github.com/rknightion/meraki-dashboard-exporter/issues/369) [#370](https://github.com/rknightion/meraki-dashboard-exporter/issues/370)
* **collectors:** correct stale collector_timeout default comment (120s -&gt; 240s) ([476bee5](https://github.com/rknightion/meraki-dashboard-exporter/commit/476bee5c08f46f890b389ffa7a31fd2d1f285498)), closes [#452](https://github.com/rknightion/meraki-dashboard-exporter/issues/452)
* **config:** drop ghost PATH_PREFIX/ENABLE_HEALTH_CHECK note and wrong SAMPLING_RATE section from generator ([2f7711e](https://github.com/rknightion/meraki-dashboard-exporter/commit/2f7711ebfbc95926a239c13980fbf572c828d946)), closes [#574](https://github.com/rknightion/meraki-dashboard-exporter/issues/574)
* **config:** generate .env.example from the config schema; complete config.md; flag data-log event costs ([0dab06d](https://github.com/rknightion/meraki-dashboard-exporter/commit/0dab06d766a5136abccea56f82e25643d0070b48))
* declare v1 distribution = container image + Helm chart only (no PyPI) ([f119c7a](https://github.com/rknightion/meraki-dashboard-exporter/commit/f119c7a57a06d75953721c1e9b2928ed3ff5b222)), closes [#602](https://github.com/rknightion/meraki-dashboard-exporter/issues/602)
* document SERVER__API_TOKEN + beta-API posture, sweep .env.example, point to generated endpoints ([7638f6e](https://github.com/rknightion/meraki-dashboard-exporter/commit/7638f6ee591fa84e92177c99cc2d6c1a4cf05b10)), closes [#565](https://github.com/rknightion/meraki-dashboard-exporter/issues/565) [#572](https://github.com/rknightion/meraki-dashboard-exporter/issues/572) [#576](https://github.com/rknightion/meraki-dashboard-exporter/issues/576) [#604](https://github.com/rknightion/meraki-dashboard-exporter/issues/604) [#281](https://github.com/rknightion/meraki-dashboard-exporter/issues/281)
* fix stale/incorrect docs-site content ([2b5aa07](https://github.com/rknightion/meraki-dashboard-exporter/commit/2b5aa07f0a12ce55e1236c55185457352b099d57)), closes [#351](https://github.com/rknightion/meraki-dashboard-exporter/issues/351) [#352](https://github.com/rknightion/meraki-dashboard-exporter/issues/352) [#353](https://github.com/rknightion/meraki-dashboard-exporter/issues/353) [#354](https://github.com/rknightion/meraki-dashboard-exporter/issues/354) [#355](https://github.com/rknightion/meraki-dashboard-exporter/issues/355) [#356](https://github.com/rknightion/meraki-dashboard-exporter/issues/356) [#357](https://github.com/rknightion/meraki-dashboard-exporter/issues/357) [#358](https://github.com/rknightion/meraki-dashboard-exporter/issues/358) [#359](https://github.com/rknightion/meraki-dashboard-exporter/issues/359) [#360](https://github.com/rknightion/meraki-dashboard-exporter/issues/360)
* **geo:** content-shape pass for LLM/search retrievability ([863f7e0](https://github.com/rknightion/meraki-dashboard-exporter/commit/863f7e0bb596dac47f536b1430bd0c470abf5906))
* **metrics:** disambiguate webhook counters and org-vs-exporter API request HELP (MET-12) ([42322b6](https://github.com/rknightion/meraki-dashboard-exporter/commit/42322b682bcb748f6f605e1df30b0505e8ef5e4a)), closes [#539](https://github.com/rknightion/meraki-dashboard-exporter/issues/539)
* **metrics:** state data window/lag in windowed-metric HELP strings (MET-09) ([9b31a3e](https://github.com/rknightion/meraki-dashboard-exporter/commit/9b31a3e385185454610e43ff903a54e2076bed4f)), closes [#536](https://github.com/rknightion/meraki-dashboard-exporter/issues/536)
* **mr:** guardrail — never wire liveTools/beta MR endpoints into passive collectors ([269ec6a](https://github.com/rknightion/meraki-dashboard-exporter/commit/269ec6a9640e3a03bd5f41c958f86e855fd4aeeb)), closes [#284](https://github.com/rknightion/meraki-dashboard-exporter/issues/284)
* **otel:** correct SAMPLING_RATE (normal pydantic setting) and TLS-via-OTEL__INSECURE=false claims ([9ea11a6](https://github.com/rknightion/meraki-dashboard-exporter/commit/9ea11a6384f5c685fe4c24dc3b1dab02cdefbbbb)), closes [#573](https://github.com/rknightion/meraki-dashboard-exporter/issues/573)
* **otel:** document the OTLP-bridge parity envelope and log-level spellings ([dfe4ff1](https://github.com/rknightion/meraki-dashboard-exporter/commit/dfe4ff1caf208865de8895f8c16a2c8723970904)), closes [#641](https://github.com/rknightion/meraki-dashboard-exporter/issues/641) [#643](https://github.com/rknightion/meraki-dashboard-exporter/issues/643) [#644](https://github.com/rknightion/meraki-dashboard-exporter/issues/644)
* reconcile org-collector docs with the Wave-2 code fixes ([9a0545a](https://github.com/rknightion/meraki-dashboard-exporter/commit/9a0545a00b3c27712b72ca6e8f4e922ba9d24222))
* regenerate config/metrics reference for cardinality + scale settings ([#540](https://github.com/rknightion/meraki-dashboard-exporter/issues/540)/[#550](https://github.com/rknightion/meraki-dashboard-exporter/issues/550)) ([838ef02](https://github.com/rknightion/meraki-dashboard-exporter/commit/838ef02b36c32d0e5b00abb088e9fd06f4a593a5))
* regenerate metrics reference for [#274](https://github.com/rknightion/meraki-dashboard-exporter/issues/274)/[#277](https://github.com/rknightion/meraki-dashboard-exporter/issues/277) new metrics ([f76d984](https://github.com/rknightion/meraki-dashboard-exporter/commit/f76d984e009fe30cf724af8cbe4025a746b89c29))
* regenerate metrics/collector reference for M1 ([a6af126](https://github.com/rknightion/meraki-dashboard-exporter/commit/a6af1266cbb652def6e407788dc78e8f7e051e72))
* regenerate reference docs for DNS metrics + dns_cache_max_entries ([#319](https://github.com/rknightion/meraki-dashboard-exporter/issues/319)/[#543](https://github.com/rknightion/meraki-dashboard-exporter/issues/543)) ([d666ab7](https://github.com/rknightion/meraki-dashboard-exporter/commit/d666ab75119a970c1ecafb0da5246b29d7d4ae7e))
* regenerate reference docs; fix config-docs generator relative-import load ([1e9d8ec](https://github.com/rknightion/meraki-dashboard-exporter/commit/1e9d8ec8a953ea66a2eef22ac5728ed652ed9ba5))
* regenerate reference pages to match current generator intro strings ([c979db9](https://github.com/rknightion/meraki-dashboard-exporter/commit/c979db998da025dcaa33b032bce4bac5681065d6))
* **scale:** quantitative API-budget sizing formula + sharding/HA guide ([#542](https://github.com/rknightion/meraki-dashboard-exporter/issues/542), [#568](https://github.com/rknightion/meraki-dashboard-exporter/issues/568)) ([bd4ecca](https://github.com/rknightion/meraki-dashboard-exporter/commit/bd4ecca6deaef5acb215969b8cd118102de3eb48))
* **stability:** publish metric stability & deprecation policy (GAP-01) ([64bc2e6](https://github.com/rknightion/meraki-dashboard-exporter/commit/64bc2e6c8914fd32808b592f9c57ceb54248ec0a)), closes [#535](https://github.com/rknightion/meraki-dashboard-exporter/issues/535)
* v1 onboarding pages — support matrix, freshness, troubleshooting, privacy, positioning ([#566](https://github.com/rknightion/meraki-dashboard-exporter/issues/566), [#567](https://github.com/rknightion/meraki-dashboard-exporter/issues/567), [#570](https://github.com/rknightion/meraki-dashboard-exporter/issues/570), [#559](https://github.com/rknightion/meraki-dashboard-exporter/issues/559), [#616](https://github.com/rknightion/meraki-dashboard-exporter/issues/616)) ([281f899](https://github.com/rknightion/meraki-dashboard-exporter/commit/281f899eba2ebf1d1cb7b9405c37e24a9843edda))

## [0.31.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.30.1...v0.31.0) (2026-06-30)


### Features

* **apidrift:** detect Meraki API drift on consumed operations ([bc07e1a](https://github.com/rknightion/meraki-dashboard-exporter/commit/bc07e1a9fd315c34e898bc01241c6429ea9caad1))
* Meraki API drift detection ([1aa88c4](https://github.com/rknightion/meraki-dashboard-exporter/commit/1aa88c4373661368a907fd7a3031e0d57fcb27ed))


### Bug Fixes

* **security:** harden apidrift live-url against SSRF; repair invalid .snyk policy ([56f7435](https://github.com/rknightion/meraki-dashboard-exporter/commit/56f74354267433c4b98f260742f8a1a9174bd453))


### Code Refactoring

* **models:** map models to source ops, fix vlan type, drop dead models ([3b4f96a](https://github.com/rknightion/meraki-dashboard-exporter/commit/3b4f96ac3f703d0d4706157b0e7d943a5b5819f9))


### Dependencies

* drop unused 'safety' runtime dependency (removes vulnerable nltk) ([f711738](https://github.com/rknightion/meraki-dashboard-exporter/commit/f711738f12f6d586d0a25b7e237249aa4e97ced9))

## [0.30.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.30.0...v0.30.1) (2026-06-26)


### Bug Fixes

* **docker:** build multi-arch images on native runners ([487ee51](https://github.com/rknightion/meraki-dashboard-exporter/commit/487ee5192f583b8e2663ff3db1a618387707c055)), closes [#221](https://github.com/rknightion/meraki-dashboard-exporter/issues/221)
* **docs:** remove glightbox slide_effect option (rejected by zensical 0.0.44) ([8e1aecd](https://github.com/rknightion/meraki-dashboard-exporter/commit/8e1aecd3ae38c31f3dc1bed09cc6b8f47cfc244a))

## [0.30.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.29.0...v0.30.0) (2026-05-08)


### Features

* **config:** add NetworkFilterSettings model ([d768050](https://github.com/rknightion/meraki-dashboard-exporter/commit/d7680501333374b597fd4daf47e0ad136904f029))
* **config:** wire network_filter into Settings ([bed4c59](https://github.com/rknightion/meraki-dashboard-exporter/commit/bed4c59c9b6af291cb963f0b49e8c14fef0bfd14))
* **core:** add NetworkFilter resolver ([d11209f](https://github.com/rknightion/meraki-dashboard-exporter/commit/d11209f1a9dd1102b6e9904d526754e16f906588))
* **inventory:** apply NetworkFilter at the read path ([e2bc90f](https://github.com/rknightion/meraki-dashboard-exporter/commit/e2bc90fdc5898b6d9b4aa15a8e1a39d38432d6ca))
* **network-filter:** wire startup, fail-fast, metrics, and docs ([87f7619](https://github.com/rknightion/meraki-dashboard-exporter/commit/87f7619a84faa484a86745ebfbd0df45649cf94a))


### Bug Fixes

* **collectors:** apply NetworkFilter to org-wide device endpoints ([2c21787](https://github.com/rknightion/meraki-dashboard-exporter/commit/2c21787e2025fe2fbabb1ef9f1d7b8745f927e85))
* **inventory:** validate SDK responses before caching ([7392b61](https://github.com/rknightion/meraki-dashboard-exporter/commit/7392b61f0c7ee2d38fbb2b2424109228fbe8ef9a))
* **metric:** use binary value instead of label for network_filter_match ([a4c9436](https://github.com/rknightion/meraki-dashboard-exporter/commit/a4c943655a65390fe8bf7438712e1cdc41ecfc34))
* validate API responses to handle SDK exhausted-retry error shape ([6d769f7](https://github.com/rknightion/meraki-dashboard-exporter/commit/6d769f7cb07da1691063025af6eb52ecf567c7c6))


### Code Refactoring

* **collectors:** route network fetches through inventory ([c92803a](https://github.com/rknightion/meraki-dashboard-exporter/commit/c92803a8ebb74452e87ff2aac8aedc39d2ead6bb))
* route network health device/network lookups through inventory cache ([8ed0969](https://github.com/rknightion/meraki-dashboard-exporter/commit/8ed09691d1e222d2a974d92ba3dfd99c892ae642))


### Documentation

* add limited-testing warning to readme, docs site, and release notes ([7032af1](https://github.com/rknightion/meraki-dashboard-exporter/commit/7032af11d1318986eed3a510a592f2f985e83c04))

## [0.29.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.28.2...v0.29.0) (2026-04-15)


### Features

* add /status health dashboard endpoint ([172a23c](https://github.com/rknightion/meraki-dashboard-exporter/commit/172a23c1cf08cd072b2963b5fe65b47670f0e148))
* add firewall & security policy collector for MX appliances ([543b461](https://github.com/rknightion/meraki-dashboard-exporter/commit/543b46110396c30e662ceb7ca0ce670b6e95f164))
* add Kubernetes Helm chart ([dc429a6](https://github.com/rknightion/meraki-dashboard-exporter/commit/dc429a67a74fe4ad4218197558d89bc4fd17bed1))
* add tier-aware metric expiration ([33aa55a](https://github.com/rknightion/meraki-dashboard-exporter/commit/33aa55a8f084227eeba9368c04842f528c852110))
* Waves 3-5 remaining source and test changes ([ca95923](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca9592336f1be9bd13922826c17cacfcb6b42f75))


### Bug Fixes

* add type annotations to ms_stack test helper function ([dfba644](https://github.com/rknightion/meraki-dashboard-exporter/commit/dfba64469527e6fb8e861b157cd60586ef415134))
* bound packet metric and MS collector caches ([f9953a9](https://github.com/rknightion/meraki-dashboard-exporter/commit/f9953a9a93fed4f7a3618cd103ef9f816a8a1033))
* cap collector-internal smoothing at 30% of timeout budget ([800c81e](https://github.com/rknightion/meraki-dashboard-exporter/commit/800c81e6a596ebbbc885b100a752e7bf4e8cc59f))
* increase default collector timeout from 120s to 240s ([fcab2e8](https://github.com/rknightion/meraki-dashboard-exporter/commit/fcab2e872e43a098a0efea6ca03a37f46f74aec1))
* rename POE metric enums from WATTS to WATTHOURS ([fd4238e](https://github.com/rknightion/meraki-dashboard-exporter/commit/fd4238e2771036ac53fd21851cd560b5ce083fa5))
* replace Python 2 exception syntax with tuple form ([f68ebdf](https://github.com/rknightion/meraki-dashboard-exporter/commit/f68ebdf63387c4e9ed7bfa4337eba17e24bef511))
* update TemplateResponse for Starlette 1.0 and parallelize MSStackCollector ([0f3cd48](https://github.com/rknightion/meraki-dashboard-exporter/commit/0f3cd489291f15e3675d5a7a95e58580e698ddb2))
* use device_lookup for MR radio metric labels ([#199](https://github.com/rknightion/meraki-dashboard-exporter/issues/199)) ([644e695](https://github.com/rknightion/meraki-dashboard-exporter/commit/644e6950b4d886f41ea74a99e6d1bcaa1003b547))


### Code Refactoring

* improve API client type safety ([927728f](https://github.com/rknightion/meraki-dashboard-exporter/commit/927728f2e72abaf8b85ef7f5c0a04ae8c496b9ef))
* standardize sub-collector init and API updates ([64eaf9f](https://github.com/rknightion/meraki-dashboard-exporter/commit/64eaf9fcab3ccdc777a12b97f31d6101e2fbe30b))


### Documentation

* add API call reduction audit ([6f3a1f4](https://github.com/rknightion/meraki-dashboard-exporter/commit/6f3a1f41778f7635c74ec21a1613b6b721eff1a5))
* add improvement roadmap spec and Wave 1 implementation plan ([60c6357](https://github.com/rknightion/meraki-dashboard-exporter/commit/60c6357ad335525d92a95c1d802d58eb35f42ad7))
* add log aggregation examples with Grafana Alloy and LogQL ([d793627](https://github.com/rknightion/meraki-dashboard-exporter/commit/d7936270523c209d202aa6c263806a6fc3f0d054))
* add scaling guide with deployment recommendations ([dc2a798](https://github.com/rknightion/meraki-dashboard-exporter/commit/dc2a798a00db0e0d1c9b69f7c2fcf8fe7424a54b))
* update CLAUDE.md files across project ([e299f28](https://github.com/rknightion/meraki-dashboard-exporter/commit/e299f28e1493daae868ae83d9afa3825735d28db))

## [0.28.2](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.28.1...v0.28.2) (2026-03-26)


### Bug Fixes

* **deps:** update dependency meraki to v2.2.0 ([#173](https://github.com/rknightion/meraki-dashboard-exporter/issues/173)) ([342aa2e](https://github.com/rknightion/meraki-dashboard-exporter/commit/342aa2ed7ea83764cd28ee63b8949128be75521b))
* **devices:** use availability_status field for device status detection ([4e40908](https://github.com/rknightion/meraki-dashboard-exporter/commit/4e409085bc8edb69c4ca6b89eff5078f05701c5d)), closes [#186](https://github.com/rknightion/meraki-dashboard-exporter/issues/186)


### Code Refactoring

* **devices:** remove common metrics collection from device-specific collectors ([8ec6095](https://github.com/rknightion/meraki-dashboard-exporter/commit/8ec6095f3fc7613cc93fd6e6f34189c8d2694cbd))

## [0.28.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.28.0...v0.28.1) (2026-03-13)


### Dependencies

* switch meraki from git to PyPI source & update ([8bc84a4](https://github.com/rknightion/meraki-dashboard-exporter/commit/8bc84a4776d40e6be41d863c9c8c36adbfb8d9fa))

## [0.28.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.27.1...v0.28.0) (2026-03-13)


### Features

* add API metrics instrumentation ([a688581](https://github.com/rknightion/meraki-dashboard-exporter/commit/a688581f0381d902d49837751c3ddc53db5322ae))
* add collector management helper methods ([caa563a](https://github.com/rknightion/meraki-dashboard-exporter/commit/caa563a3afa45668eafe6531ef1ce30c32b3ef8f))
* add collector status display and trigger UI ([6e08cfb](https://github.com/rknightion/meraki-dashboard-exporter/commit/6e08cfbba940a266e8dc536107dd611f8959f507))
* add collector trigger endpoint ([b7b169e](https://github.com/rknightion/meraki-dashboard-exporter/commit/b7b169effee6f24e78bf65fb304060e63c720d2b))
* add manual collector trigger API endpoint ([507f0d8](https://github.com/rknightion/meraki-dashboard-exporter/commit/507f0d879ad10831ffa058d30c768bb0e433d5c7))
* add MX appliance uplink status metrics ([ad153ef](https://github.com/rknightion/meraki-dashboard-exporter/commit/ad153ef758a3d5fd99d556083c11a5c35dbc5e5a))
* add MX appliance uplink status metrics ([09d3554](https://github.com/rknightion/meraki-dashboard-exporter/commit/09d3554f4146533d25d35e809c2d7635e8455a1a))
* add MX uplink info metric ([99c33c1](https://github.com/rknightion/meraki-dashboard-exporter/commit/99c33c1bad8f90e60f1eba92ce5d82aa6cf43fb0))
* add new observability metrics ([abc0dec](https://github.com/rknightion/meraki-dashboard-exporter/commit/abc0dec436dc937bb555a13c60f26a3db9fdcaa7))
* add thread-safe metrics initialization ([abed04b](https://github.com/rknightion/meraki-dashboard-exporter/commit/abed04b60913dbebb5c632f83baf852418f74fef))
* **api:** add rate limiting and collection smoothing ([d1e56ef](https://github.com/rknightion/meraki-dashboard-exporter/commit/d1e56ef923f701bf6cb7464f004b346c0a180f0c))
* **core:** add timeout-based smoothing cap ([4834801](https://github.com/rknightion/meraki-dashboard-exporter/commit/483480191a9e8eb13593a995a24c26b32dab124f))
* enhance startup logging and discovery ([fb98bdc](https://github.com/rknightion/meraki-dashboard-exporter/commit/fb98bdcefd866392f5eba658df493428d470ef77))
* **inventory:** add device availability caching ([1ea56e9](https://github.com/rknightion/meraki-dashboard-exporter/commit/1ea56e9803b4da74689a466f1873fc90a7159da7))
* **logging:** add smoothing cap to startup ([56fc174](https://github.com/rknightion/meraki-dashboard-exporter/commit/56fc174e729fe901dfffb9c36ca5dc38301063cf))
* **otel:** add metrics export routing config ([e199645](https://github.com/rknightion/meraki-dashboard-exporter/commit/e199645b729a320502c6c77df2751d0dbebe63db))
* **otel:** add metrics filtering system ([a67287e](https://github.com/rknightion/meraki-dashboard-exporter/commit/a67287e223a0a19c3e5d37dba2647a9d0503e48b))
* **otel:** integrate filtering into app ([84633f0](https://github.com/rknightion/meraki-dashboard-exporter/commit/84633f07ecf96961a8495a6fcf335b0ff08d6e2e))
* **ui:** expose smoothing cap diagnostics ([da6bc9b](https://github.com/rknightion/meraki-dashboard-exporter/commit/da6bc9b0eb96b9414b66d7cf9057f7e5756322d3))


### Bug Fixes

* **ci:** skip registry cache on PRs to prevent 403 errors ([e971085](https://github.com/rknightion/meraki-dashboard-exporter/commit/e971085e8ad49752f729700ee0eb7b71e03b0813))
* clear stale device status label series ([d0de7e4](https://github.com/rknightion/meraki-dashboard-exporter/commit/d0de7e408ebfd2d0672264bef6b29c2000134ac3))
* clear stale MX uplink status labels ([57420b9](https://github.com/rknightion/meraki-dashboard-exporter/commit/57420b9a3830fbff541836bac888cd51452f7f1f))
* **device:** improve status result validation ([97364ad](https://github.com/rknightion/meraki-dashboard-exporter/commit/97364ade390280c67ea23f7ec0f7462e119cdd7a))
* ensure metrics available in inventory service ([d856ed0](https://github.com/rknightion/meraki-dashboard-exporter/commit/d856ed038d54fa24e4a368033eeb7f9f63a8511b))
* improve retry logic with jitter and Retry-After ([98be37e](https://github.com/rknightion/meraki-dashboard-exporter/commit/98be37e9ecf86101ec6b1b3ed5998c2ec5be8478))
* **ms:** add SDK method availability check ([2b2a99c](https://github.com/rknightion/meraki-dashboard-exporter/commit/2b2a99c104823ecf8d0a3591ae2612e25c77cce8))
* **ms:** correct API endpoint for switch ports status ([c9f551d](https://github.com/rknightion/meraki-dashboard-exporter/commit/c9f551dcb7183f3301863d8cc27e721e511e6275))
* prevent race conditions in device lookup ([ecdbfce](https://github.com/rknightion/meraki-dashboard-exporter/commit/ecdbfce75f4fb34e589cf56f3bdc188d5745c2ed))
* resolve test failures in device collector and error handling tests ([4707340](https://github.com/rknightion/meraki-dashboard-exporter/commit/4707340089047dfe23b86f803a437defefe79da2))
* secure sensitive data masking in logs ([89120a4](https://github.com/rknightion/meraki-dashboard-exporter/commit/89120a41b327ba084960501a0cece359cfffc753))


### Performance Improvements

* **mr:** optimize to network-level collection ([3d4a0a4](https://github.com/rknightion/meraki-dashboard-exporter/commit/3d4a0a4ca09a73db75fd21dd93830643d157e1de))


### Code Refactoring

* add collector tracking infrastructure ([c33bdef](https://github.com/rknightion/meraki-dashboard-exporter/commit/c33bdef2bd561ffba49661764ade006afa6544bd))
* add concurrency control to collector execution ([a5c59c7](https://github.com/rknightion/meraki-dashboard-exporter/commit/a5c59c7ba6d21a95fcdd27986aa60981d2c83656))
* **alerts:** use inventory cache for data ([16f29b8](https://github.com/rknightion/meraki-dashboard-exporter/commit/16f29b8b3d115d15186bdbe8c63cb9e98973cbf8))
* **api:** use inventory cache in APIHelper ([4d7feb0](https://github.com/rknightion/meraki-dashboard-exporter/commit/4d7feb04183244a9794d46ce0b8c77a3d94ec629))
* **ci:** simplify docs workflow and remove deps ([800196b](https://github.com/rknightion/meraki-dashboard-exporter/commit/800196be575123db940e913f5c6ff12309ae1c12))
* **collectors:** add inventory access pattern ([36b6941](https://github.com/rknightion/meraki-dashboard-exporter/commit/36b6941c9f741c5efb93381515341452a355a937))
* **config:** use inventory cache for orgs ([3a217ca](https://github.com/rknightion/meraki-dashboard-exporter/commit/3a217caf4792160fe6bf0a120ee31c17af104fb3))
* **device:** use inventory for availability ([a5cff09](https://github.com/rknightion/meraki-dashboard-exporter/commit/a5cff093c6861e9212cfe795e1065329741e9f41))
* enhance batch processing in collectors ([001bd0c](https://github.com/rknightion/meraki-dashboard-exporter/commit/001bd0c157f495b18f8ad73942dd21c9e0378581))
* improve startup sequence with sequential init ([4dcace4](https://github.com/rknightion/meraki-dashboard-exporter/commit/4dcace425d4649fe43a2316a8a34fdd915f71ea3))
* **metrics:** rename to meraki_exporter_ prefix ([6a983cf](https://github.com/rknightion/meraki-dashboard-exporter/commit/6a983cf5aef22a00e15ff42a38367d5363f2fcc4))
* **otel:** remove span metrics processor ([cef99d5](https://github.com/rknightion/meraki-dashboard-exporter/commit/cef99d546fe2d25478e8e49829676665676f3a61))
* remove unused imports and metrics code ([ca8721e](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca8721e08bdfb4ad2e90d8105ddbf37c528782c6))
* reuse AsyncMerakiClient metrics counter ([a4ebab9](https://github.com/rknightion/meraki-dashboard-exporter/commit/a4ebab9eec3b3eb2dfb2be6ca062c03d4ac5e5d0))
* simplify config defaults and add docs tooling ([6cd4a6f](https://github.com/rknightion/meraki-dashboard-exporter/commit/6cd4a6f80c52c150631ff26632061ef07ce69e0f))
* use instrumented API calls ([f46afc4](https://github.com/rknightion/meraki-dashboard-exporter/commit/f46afc49ed3f599d4e43cd114d6677aa45b343cf))


### Documentation

* add missing parameter documentation ([621b81f](https://github.com/rknightion/meraki-dashboard-exporter/commit/621b81f7c51f741dcacb0866f8d1f65168e9cffe))
* clean up formatting and descriptions ([9fa79c6](https://github.com/rknightion/meraki-dashboard-exporter/commit/9fa79c6ebaa296a45fad909d788c3b0f64a8ca57))
* **config:** update configuration reference ([c9ff636](https://github.com/rknightion/meraki-dashboard-exporter/commit/c9ff636c159fb7da9a012d28ea4e9608ebd1d0e8))
* improve OpenTelemetry configuration ([a8e1a48](https://github.com/rknightion/meraki-dashboard-exporter/commit/a8e1a4868bbbc32d56d9d7d344f6c91959cda374))
* **metrics:** update metrics documentation ([9ff5b3a](https://github.com/rknightion/meraki-dashboard-exporter/commit/9ff5b3a417f4460da25ee16d6960406629f4ddaf))
* **otel:** update observability guides ([fdd0c64](https://github.com/rknightion/meraki-dashboard-exporter/commit/fdd0c644ccf914748acac11b2ba7030956089c7e))
* remove ADR and patterns sections ([8dc3710](https://github.com/rknightion/meraki-dashboard-exporter/commit/8dc3710b5839da9ab86515e6928047a0be27cb73))
* streamline collector documentation ([ca79d1c](https://github.com/rknightion/meraki-dashboard-exporter/commit/ca79d1cc575d00e907fbc3c89fa352bd71fd6192))
* update ([8c05f71](https://github.com/rknightion/meraki-dashboard-exporter/commit/8c05f717d3eab6bc2946fee4b1790afc80d30a70))
* update API configuration reference ([05c56e3](https://github.com/rknightion/meraki-dashboard-exporter/commit/05c56e38d3cf230e5aca8a3d951434c138a6af12))
* update endpoint reference ([4f56bb1](https://github.com/rknightion/meraki-dashboard-exporter/commit/4f56bb1a2b9c2d29c4c7d96da2be92a543f0131e))
* update getting started and guides ([c148640](https://github.com/rknightion/meraki-dashboard-exporter/commit/c1486405be62e4aaf3f16b8ef4780caa89f34f50))
* update metrics overview and index ([381330f](https://github.com/rknightion/meraki-dashboard-exporter/commit/381330f138578cfbeefe58aec8413cfe0a7e956f))

## [0.27.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.27.0...v0.27.1) (2025-12-01)


### Bug Fixes

* add automated docker build on release creation ([c6e3328](https://github.com/rknightion/meraki-dashboard-exporter/commit/c6e332859e8da0494e245f1203208c2f7900afb2))

## [0.27.0](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.26.1...v0.27.0) (2025-12-01)


### Features

* add retry mechanism for rate-limited API responses ([7177659](https://github.com/rknightion/meraki-dashboard-exporter/commit/7177659d07f100a1f69fa454342fc690cf128bfe))


### Bug Fixes

* **error-handling:** add api error response validation ([d4708df](https://github.com/rknightion/meraki-dashboard-exporter/commit/d4708dff439700baae1cc364fa93784a4647bbd9))


### Documentation

* add comprehensive changelog for version 0.26.1 ([bc70586](https://github.com/rknightion/meraki-dashboard-exporter/commit/bc70586248d8cf6c63c0df1d01525aa60a6f2786))

## [0.26.1](https://github.com/rknightion/meraki-dashboard-exporter/compare/v0.26.0...v0.26.1) (2025-12-01)


### Bug Fixes

* remove error suppression from docker help test ([3a4af40](https://github.com/rknightion/meraki-dashboard-exporter/commit/3a4af403918e7dcab850e7b37d41f5384fcbe30f))


### Code Refactoring

* replace asyncio with inspect for coroutine detection ([d9976c1](https://github.com/rknightion/meraki-dashboard-exporter/commit/d9976c103a0708a82f82cbdf7329dc6ae3487c4a))


### Documentation

* rewrite collector reference with practical usage guide ([489d631](https://github.com/rknightion/meraki-dashboard-exporter/commit/489d631a42a0b78cacc1f4887a0f0c70a06036b7))

## Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.26.1] - 2025-12-01

### Highlights
- Bounded parallel collection with shared inventory caching and configurable batch sizes to speed up multi-org runs and cut API calls.
- Docker-first packaging with a dedicated entrypoint plus a refreshed dependency stack targeting Python 3.14.
- Wireless SSID collection fixes that align with the latest Meraki APIs for more accurate MR metrics.
- Documentation overhaul (new collector guide, config updates, SEO/social cards) and release automation via release-please.

### Features & Improvements
- Added an inventory caching service (organizations, networks, devices) with TTLs, new collector concurrency/cache metrics, and the metric expiration framework controlled by `MERAKI_EXPORTER_MONITORING__METRIC_TTL_MULTIPLIER`.
- Collectors now use `ManagedTaskGroup` bounded concurrency and larger configurable batch sizes (devices 20, networks 30, clients 20 by default) for faster collection.
- Docker image rebuilt around `docker-entrypoint.py` and docs now recommend Docker as the primary deployment path.
- Expanded `.env.example` with grouped settings, OTEL/monitoring options, and added `uv.lock` for reproducible installs; exposed the package `main` for easier embedding.
- Improved OpenTelemetry tracing coverage and API client hooks; added Claude PR/code-review workflows and release-please automation.

### Fixes
- MR wireless collector now paginates SSID status, parses radio details correctly, and uses the organization summary SSID usage endpoint.
- Device type detection falls back to `productType` when the model prefix is unknown (thanks @dmitchsplunk for the first external contribution in #83).
- Docker CLI help test no longer suppresses errors, ensuring failures surface during CI.

### Documentation
- Collector reference rewritten into a practical usage guide; configuration docs updated with new settings and metric TTL guidance.
- Documentation site moved to https://m7kni.io with new SEO/social assets and Docker-first getting started flow.

### CI/CD
- Baseline runtime and CI bumped to Python 3.14 with refreshed dependency pins and pre-commit hooks.
- CI simplified to Ubuntu-only testing, optimized PR Docker builds, and removed legacy workflows (PyPI publish, Dependabot, CodeQL, etc.).

### Contributors
- @dmitchsplunk for improving device type detection (first external community contribution).
