# VoxType — Freeze Manifest

- **Frozen At**: `2026-12-28 08:50:22 UTC`
- **Baseline Commit**: `b4d779aac7547733e6966047fadfb4c09b2c3503` (`b4d779a`)
- **Freeze Tag**: `v0.3.0-frozen`
- **Independent Audit Score**: `4.00 / 5 (Round-4 baseline) + v0.3.0 Mac Browser Mic Verified`
- **Verification Gate**: `verify.sh 87/87 PASS + Chromium CDP Mac-Mic 4/4 PASS (exit 0)`
- **Runtime**: Python `3.12.3` / `Linux-6.18.38+-aarch64-with-glibc2.39`
- **Locked Independent Probe**: `tests/adversarial_probe.py` (`15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f`)

## Frozen Deliverables & SHA-256 Checksums

| Path | Bytes | SHA-256 |
|---|---:|---|
| `dist/voxtype-0.3.0-py3-none-any.whl` | 77040 | `364a1fbec08ad9c00d681c2a747102e0afc9c7be1c37272dfc24a76d6c4e2615` |
| `docs/ASSESSMENT_REPORT.md` | 42357 | `169d6e974a26a0b272b7deb68cee62c21265d1c5c0f267065338a85d199435da` |
| `docs/DESIGN_AND_DECISIONS.md` | 14042 | `2d39d64ab339c604074665d82c37e84609384884b0ae9f94694b5f9c599e6a79` |
| `docs/HUMAN_AI_LOG.md` | 10757 | `5d47176de83bb17d0d5cd494c81aa55b310e35ab5d5fced1020bed97a1d70ff9` |
| `docs/TEST_AND_DEBUG.md` | 11667 | `1ca743af46f7fa70f49e357d38ddc5da3872b8cd2bb026401f34903e1d9f2979` |
| `pyproject.toml` | 655 | `a2593782e19fae2999b70df50bf5bd97120688860c909e7cd532279cb3b300ed` |
| `src/voxtype.egg-info/PKG-INFO` | 14293 | `ec666dd3e1b03886fa6edecbf5161e7158868667725cc0eb528e7bc2a134897e` |
| `src/voxtype.egg-info/SOURCES.txt` | 817 | `94c3064b1a6cecd8b0537391bfa3c45bd062c7a912d4e0af35b7db203496f503` |
| `src/voxtype.egg-info/dependency_links.txt` | 1 | `01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b` |
| `src/voxtype.egg-info/entry_points.txt` | 46 | `3781e25a28e460c6c5e4b351ef1d29042b216667f5fcf5df149166fa3c6c09ff` |
| `src/voxtype.egg-info/requires.txt` | 94 | `5277bfac89e842b7741444399e4335079a11e0e2b4f2ce1068e7fd5d263611c4` |
| `src/voxtype.egg-info/top_level.txt` | 8 | `eea4a6183bb43bce5838e5a4dfe355e3bab2c2800ee1135ba04d2994c482d9ba` |
| `src/voxtype/__init__.py` | 123 | `ef97e2943ff7c0e4159f4cc20de9168e89aafc1c4949d19dd9ecaeacceb509d7` |
| `src/voxtype/__main__.py` | 80 | `7dd03541605ee4b357d1f6ed6895dad7e770121ae0ff8b12ff95278da6a370ca` |
| `src/voxtype/atspi_inspector.py` | 3042 | `fa570fa10e437c6321e11d135c0d9b3e1f7fdaf59f455bd6473c6a17230cc1df` |
| `src/voxtype/audio.py` | 13283 | `e8c916d3b9605f7c546ba40c55e6aa72a47183590dc7682462102f660adfd162` |
| `src/voxtype/engine.py` | 27369 | `33cd947aabf6cd08b452679df34cf3ea5e60206b86a11194f326cbdfa964e1f3` |
| `src/voxtype/hud_x11.py` | 16343 | `4b94dfb18e10ab15ff366bf0f7143921728c9e39e99cb067f022d8b50de6b57f` |
| `src/voxtype/main.py` | 3800 | `7601ae164e338789fb2f9e01eb90009f256f7f793e7fb5795bd03f4a17b780c2` |
| `src/voxtype/models.py` | 10549 | `9c92d3396d9bf19bb96f737e49af88dd03cf6c0b16c0eafe87d9daa4f8642af9` |
| `src/voxtype/os_adapter.py` | 28691 | `a4b50ae9db8fc7fb0c89294100bd6e594075cca1de030ca7a1ea837d5723814c` |
| `src/voxtype/pipeline.py` | 14457 | `273da170ccd95d32edcc4b4195f82d8138e72d44fff1719a79dadce484f5fee3` |
| `src/voxtype/platform_skeletons.py` | 7947 | `9a71296a2e9c5523bf4494b7fd0258bfadc3353c8cd7468b73af14b68e0aa307` |
| `src/voxtype/proc_guard.py` | 8190 | `f063abc1ea361951f01797dea88ad7e51c17cd5bb8ecacc6ec2013822355a0cb` |
| `src/voxtype/server.py` | 15860 | `33186ec0fa4e3ecbb5adcd7d6b4dbf8478626e55f75aa4f93a79a383cbd4dbff` |
| `src/voxtype/static/index.html` | 68866 | `e6402b50ff1a03c92b84878b4f2051397d172f15563647c38fa3f3aadb94b3b8` |
| `src/voxtype/window_classifier.py` | 1978 | `6ab462992c51a4a671746b8a656d6b5de9466f5d75d865f62b25368e4dfe256e` |
| `src/voxtype/x11_bindings.py` | 6109 | `2150a15db29516d7bdbc270b1c9dbd5435ab1e20912cdad5bf259faca6274c14` |
| `src/voxtype/x11_clipboard.py` | 10572 | `b0d754c8f14d3ef54e225e693b97037e715166b5a22e8dab5a07326a32b4f785` |
| `tests/adversarial_probe.py` | 13636 | `15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f` |
| `tests/e2e_desktop_slice.py` | 19504 | `158ea2315b738166281c86849d0ed63c689f3fd6265ff03681ba920253852f78` |
| `tests/fixtures/spoken_k8s_review.wav` | 460880 | `680d13285f654aac0428c0a574c1b6821dc0df86c263bf36024e1e55bd29eee1` |
| `tests/fixtures/spoken_prompt_injection.wav` | 322640 | `203b11f7e91b0a0a9e62fecf33b51139e85726017e76430f2924979b142c7233` |
| `tests/fixtures/spoken_terminal_note.wav` | 505040 | `0606fd779fa89632405f9514edfbde699a8994d9f1a52a138980cb5d5c18f762` |
| `tests/test_full_suite.py` | 37792 | `396abea85b44c77b0e9f82a74e1e73fecca72661b81a3573e94d8cadd52899af` |
| `tests/test_hardcore_breakthroughs.py` | 9356 | `b20d58b4ba07faafdcf8056a04f2d6d4caa708f18e435fff88e6018156f9e3c6` |
| `tests/test_packaging_and_a11y.py` | 17375 | `66acbf2fb7eab0d14a8dd1a3ae9e222b4e192fa8457a5c1df08c55b659b42907` |
| `tests/test_unit_branches.py` | 13256 | `83cae4027c7e0bc47d8cae88766cdaa44e63dcc5097f8c2776110589c40b247a` |
| `verify.sh` | 2578 | `ce06236b6ad4356b037e5d9a80f1a0702783bfdc86e0dbefe57fe46404350d58` |

## Verification & Checkout

1. Checkout frozen tag: `git checkout v0.3.0-frozen`
2. Run reproducible verification: `bash verify.sh`
3. Recompute checksums with `sha256sum <path>` to confirm zero drift.
