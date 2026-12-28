# Q8 — 七款作品全景宣传视频（1080p 60fps）

本目录收录了完整展示 Q1–Q7 七款工程作品与 `SOP v1.2.1` 交付闭环的 1080p 60fps 宣传总片制作脚手架、口播脚本、10 帧视觉质检接触表与验收报告。

## 成品视频下载（GitHub Release）

为保持 Git 仓库克隆轻量，48.56 MB 的 1080p 60fps 高码率成品 MP4 挂载在仓库 Release 中，点击即可直接下载或播放：

- **[Q8_7Products_Promo_1080p60.mp4（1920×1080 · 60fps · 01:53.98 · 48.56 MB）](https://github.com/Kr-Yan/manus_project/releases/download/v1.0.0/Q8_7Products_Promo_1080p60.mp4)**

### 10 关键帧实抽视觉质检预览

![Q8 10-Frame Visual QA Contact Sheet](./docs/Q8_10Frame_ContactSheet.png)

---

## 技术规格（`ffprobe` 实测）

| 参数 | 实测结果 |
| :--- | :--- |
| **封装与体积** | `MP4 (+faststart)` · `48.56 MB` |
| **总时长 / 帧数** | `113.983 s`（`01:53.98` · `6,839` 帧） |
| **视频流** | `H.264 (libx264 CRF 16)` · `1920×1080` · `yuv420p` · `60.00 fps` · `3,573.6 kbps` |
| **音频流** | `AAC` · `48,000 Hz` · Stereo · `203.8 kbps`（工作室中文口播 + 116 BPM 纯器乐 BGM + 关键节点音效） |
| **母带响度 / 峰值** | `mean_volume: -19.1 dB` · `max_volume: -2.3 dB`（零削波、零黑屏） |

## 目录说明

- [`docs/PRODUCTION_AND_QA_REPORT.md`](./docs/PRODUCTION_AND_QA_REPORT.md)：完整制作规格、10 镜头音画同步反算表与抽帧质检结论
- [`docs/Q8_PROMO_SCRIPT.md`](./docs/Q8_PROMO_SCRIPT.md)：分镜口播脚本与节奏设计
- [`docs/Q8_10Frame_ContactSheet.png`](./docs/Q8_10Frame_ContactSheet.png)：成品 MP4 实抽 10 帧接触表
- [`scripts/`](./scripts/)：确定性逐帧合成与质检脚本（`render_video.py`、`build_audio.py`、`qa_verify.py`、`scene_player.html`）
