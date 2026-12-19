# Bonjour for Alpine Linux

将 **Bonjour 智能闹钟**（全志 A64 / `aarch64`）从原厂系统改刷为轻量级 **Alpine Linux 3.20**，并提供完整且可扩展的 **LVGL 三页界面、多协议音乐投屏（Squeezelite / DLNA / AirPlay）、本地离线唤醒 + 极速语音助手、Home Assistant / Music Assistant 对接与 Web 控制台**。

> [!NOTE]
> 本仓库只包含脱敏的配置模板（`*.example`），不包含任何真实的 API Key、Home Assistant Token 或 Wi-Fi 密码。
> 大体积镜像备份（`stock_boot.img`、`stock_recovery.img`）、离线中文语音模型（`vosk-model-small-cn-0.22.zip`）与一键应用包（`bonjour_release.tar.gz`）位于本仓库 **Releases (`v1.0.0`)** 中，可直接下载使用。

---

## 核心功能总览

- **LVGL 高帧率三页桌面界面（`bonjour_lvgl`）**
  - **时钟页**：60fps 呼吸冒号、平滑秒进度条、日期/星期/问候语、城市天气、气温与湿度、无网配网提示。
  - **音乐律动页**：播放 DLNA 音乐时自动切换，显示歌名、60fps 动态频谱条、进度条、时长与音量，支持实体按键调节音量与播放/暂停。
  - **语音助手页**：说出唤醒词（默认 `你好 闹钟` / `小 智`）后 **150ms 内自动切换**，按状态显示 **「我在听」**（蓝色动态声波）、**「识别思考中」**（橙色慢波浪 + 识别文本）、**「语音回复」**（绿色快波浪 + 回复文本），结束后自动切回时钟页或音乐页。
- **多协议无线音乐接收（ALSA `dmixer` 混音共存）**
  - **Squeezelite 2.0.0（SlimProto）**：对接 **Home Assistant / Music Assistant**，支持手机/网页投屏、语音点歌、同步控制与音量联动。
  - **DLNA / UPnP（`49152` 端口）**：安卓/网易云/QQ 音乐等 App 直接投屏到 `Bonjour 闹钟`，联动屏幕歌名、进度条与频谱。
  - **AirPlay（`shairport-sync`）**：iPhone / iPad / Mac 控制中心直接隔空播放到 `Bonjour`。
- **仿小爱极速语音助手（`bonjour_voice.py`）**
  - **本地离线唤醒词**：基于 Vosk 中文小模型（`/opt/vosk-cn`），断网也可唤醒。
  - **实时静音检测（VAD）**：启动自动校准房间底噪，说话结束静音约 `1.05s` 自动停录，不用傻等固定时长。
  - **音乐音量自动压低（Ducking）**：唤醒时若 `media_player.bonjour` 正在播放且音量 > 18%，自动压低至 15%，回复后恢复原音量（若本次指令为改音量/暂停则不覆盖）。
  - **四级极速路由**（尽量绕开慢速 LLM）：
    1. **本地直答（毫秒级）**：`现在几点`、`今天几号/星期几`、`天气/温度/湿度`、`打开/关闭空调`
    2. **音乐快控**：`播放 xxx` / `帮我放一首 xxx` / `来首 xxx` / `暂停` / `继续` / `下一首` / `上一首` / `音量调到 N` / `声音大/小一点`
    3. **HA Assist 全屋控制**：调用 Home Assistant `/api/conversation/process` 控制全屋智能设备
    4. **LLM 大模型兜底**：支持任意 OpenAI 兼容接口（8s 超时保护 + `ac_on`/`ac_off`/`eco_toggle` 标签）
  - **TTS 持久化预缓存**：常用短句在启动时后台预合成为 MP3 存入 `/var/cache/bonjour_tts/`，≤24 字新回复自动缓存，二次起本地秒播。
- **Web 控制台（`http://<设备IP>/`）**
  - 可视化配置大模型（支持一键拉取模型列表）、云端 ASR、TTS 音色、唤醒词、Home Assistant 地址/Token/实体 ID、Music Assistant 地址与 `media_player_id`、城市/经纬度/夜间自动调光亮度，以及扫描/切换/删除 Wi-Fi。
- **无网自动热点配网（`bonjour_wifi.py`）**
  - 未连上 Wi-Fi 时自动开启 `Bonjour-Setup` 热点（`192.168.4.1`）并提供 Captive Portal 配网页面，连接成功后自动关闭热点。
- **背光调节与定时校时**
  - `bonjour_backend.py` 根据时间段（22:00–07:00）自动切换夜间亮度，并在收到按键/唤醒 UDP（`19999`）时临时提亮。
  - `sync_time.sh` 开机及每 30 分钟通过 `crond` 自动同步时间。

---

## 系统架构

```mermaid
flowchart LR
    MIC["USB 麦克风 (plughw:2,0)"] --> VOICE["bonjour_voice.py"]
    VOICE -->|"status/text"| VTXT["/run/bonjour_voice.txt"]
    VOICE -->|"本地直答/快控/Assist"| HA["Home Assistant (8123)"]
    VOICE -->|"OpenAI 兼容 API"| LLM["云端 LLM / ASR"]
    HA -->|"music_assistant.play_media"| MA["Music Assistant (8095)"]
    MA -->|"SlimProto 3483"| SQ["squeezelite"]
    PHONE["手机 AirPlay / DLNA"] --> AP["shairport-sync / bonjour_dlna.py"]
    AP -->|"vol/state/pos/title"| DTXT["/run/bonjour_dlna.txt"]
    BACK["bonjour_backend.py"] -->|"city/w_desc/temp/hum"| STXT["/run/bonjour_state.txt"]
    VTXT & DTXT & STXT --> UI["bonjour_lvgl (LVGL 三页界面)"]
    SQ & AP & VOICE --> ALSA["ALSA dmixer (hw:2,0)"]
```

---

## 仓库目录与各模块作用

| 路径 | 作用说明 |
| :--- | :--- |
| `boot/linux-boot.img` | Alpine Linux 启动镜像（刷入 `/dev/mmcblk0p6`），挂载 `/dev/mmcblk0p1` 下的 `/mnt/data/linux` 并 `switch_root` 到 `/sbin/init` |
| `boot/build_linux_boot.py` | 重新打包 `linux-boot.img` 的脚本（使用 `cpio` 生成带 `busybox.static` 的 initramfs） |
| `boot/flash_boot.py` | 通过 SSH 将 `linux-boot.img` 写入 `/dev/mmcblk0p6` 的辅助脚本 |
| `rootfs/alpine-minirootfs-3.20.3-aarch64.tar.gz` | Alpine Linux 3.20.3 ARM64 基础根文件系统 |
| `rootfs/configure_alpine.sh` | 新系统初始化脚本：设置主机名 `bonjour-linux`、SSH（`root:bonjour`）、USB RNDIS（`192.168.7.2`）、Wi-Fi 与 `bonjour-hw` |
| `rootfs/drivers/` | 全志 A64 内核驱动与固件（`8723bs.ko` Wi-Fi、`mali.ko` GPU、`rtl_btlpm.ko` 蓝牙、`firmware/`、`ko/`） |
| `bin/bonjour_backend.py` | 天气抓取与背光控制服务；默认从 `api.open-meteo.com` 按经纬度拉取天气（若 `/etc/bonjour_ha.json` 显式配置了 `weather_id` 则优先读 HA），输出 `/run/bonjour_state.txt` |
| `bin/bonjour_dlna.py` | UPnP / DLNA 音频渲染器（端口 `49152`），调用 `mpv` 播放音频并输出 `/run/bonjour_dlna.txt`，监听 UDP `19998` 响应实体按键音量/播控 |
| `bin/bonjour_voice.py` | 语音助手核心：Vosk 离线唤醒 → VAD 录音 → ASR（未填 `asr_url` 时直接走本地 Vosk，避免 404/超时）→ 本地直答 / 音乐快控 / HA Assist / LLM → TTS 预缓存播放 |
| `bin/bonjour_web.py` | 80 端口 Web 控制台，读写 `/etc/bonjour_*.json` 并管理 `wpa_supplicant` Wi-Fi 配置 |
| `bin/bonjour_wifi.py` | 无网络守护与 AP 配网热点（`Bonjour-Setup` / `192.168.4.1`） |
| `bin/squeezelite` | 已针对 Alpine 3.20 `aarch64` 编译好的 Squeezelite 2.0.0 二进制（支持 FLAC/Vorbis/AAC/MP3/OPUS/DSD/重采样） |
| `bin/sync_time.sh` | 定时校时脚本（每 30 分钟执行一次） |
| `lvgl_app/bonjour_lvgl` | 已编译好的 ARM64 LVGL 界面程序（时钟页 / 音乐律动页 / 语音助手页） |
| `lvgl_app/main.c`、`lv_conf.h`、`Makefile` | LVGL 界面源码与编译配置 |
| `init.d/bonjour-*` | 全部 10 个 OpenRC 开机自启服务脚本 |
| `config/asound.conf` | ALSA `dmixer` 混音配置（`hw:2,0`，48kHz 双声道），让 Squeezelite / AirPlay / DLNA / 语音播报互不抢占声卡 |
| `config/shairport-sync.conf` | AirPlay（`shairport-sync`）接收配置 |
| `config/*.json.example` | 脱敏配置模板（首次安装时若目标不存在则自动复制生成） |
| `install.sh` | 一键安装脚本：装 `apk` 依赖、部署全部文件、保留已有配置、加校时定时任务、注册并启动全部服务 |

### OpenRC 服务清单

| 服务名 | 作用 |
| :--- | :--- |
| `bonjour-hw` | 加载 A64 硬件驱动、初始化 USB RNDIS (`192.168.7.2`) 与 Wi-Fi |
| `bonjour-timesync` | 开机联网校时 |
| `bonjour-backend` | 天气拉取与背光自动调节 |
| `bonjour-clock` | 运行 `/opt/lvgl_app/bonjour_lvgl` 三页界面 |
| `bonjour-airplay` | 运行 `shairport-sync` AirPlay 接收 |
| `bonjour-dlna` | 运行 `bonjour_dlna.py` DLNA 投屏接收 |
| `bonjour-squeezelite` | 运行 `squeezelite -n Bonjour -o default -C 5 -W` 对接 Music Assistant |
| `bonjour-voice` | 运行 `bonjour_voice.py` 唤醒词与语音助手 |
| `bonjour-web` | 运行 `bonjour_web.py` 80 端口 Web 控制台 |
| `bonjour-wifi` | 运行 `bonjour_wifi.py` 无网自动开热点配网 |

---

## 从零刷机流程

> [!WARNING]
> 刷写 `/dev/mmcblk0p6` 前请务必备份你设备自身的原厂 `boot.img` 与 `recovery.img`。本仓库 Releases 中提供了原厂备份 `stock_boot.img` 和 `stock_recovery.img` 供紧急回退。

### 第 1 步：部署 Alpine rootfs 到 `/dev/mmcblk0p1`（`/mnt/data/linux`）

1. 在设备原系统 shell（root）下，将 `rootfs/alpine-minirootfs-3.20.3-aarch64.tar.gz` 解压到 `/mnt/data/linux`（对应 `/dev/mmcblk0p1`）。
2. 将 `rootfs/drivers/` 与 `rootfs/configure_alpine.sh` 复制进 `/mnt/data/linux/`，chroot 进入后执行：
   ```bash
   sh /configure_alpine.sh
   ```
   完成后默认 SSH 账号密码为 `root` / `bonjour`，USB RNDIS 固定 IP 为 `192.168.7.2`。

### 第 2 步：刷写 `linux-boot.img` 到 `/dev/mmcblk0p6`

```bash
scp boot/linux-boot.img root@<设备IP>:/tmp/
ssh root@<设备IP> "dd if=/tmp/linux-boot.img of=/dev/mmcblk0p6 bs=4096 && sync && reboot"
```
*(也可直接参考/修改 `boot/flash_boot.py` 执行。)*

重启后设备会自动进入 Alpine Linux，可通过 USB RNDIS `192.168.7.2`（或连上 Wi-Fi 后的局域网 IP）SSH 登录。

### 第 3 步：一键安装应用层与全部服务

可直接克隆本仓库，或从 **Releases (`v1.0.0`)** 下载 `bonjour_release.tar.gz` 上传到设备执行：

```bash
scp bonjour_release.tar.gz root@<设备IP>:/tmp/
ssh root@<设备IP> "tar -xzf /tmp/bonjour_release.tar.gz -C /tmp && sh /tmp/bonjour_release/install.sh"
```

`install.sh` 会自动安装所需的 `apk` 运行依赖、部署全部二进制与脚本、注册并启动所有 OpenRC 服务，且不会覆盖你已有的 `/etc/bonjour_*.json` 配置。

### 第 4 步：部署离线中文唤醒模型（可选但推荐）

从 **Releases (`v1.0.0`)** 下载 `vosk-model-small-cn-0.22.zip`（约 42 MB），解压到设备的 `/opt/vosk-cn/`，并确保 `/usr/lib/libvosk.so` 已就位，然后重启语音服务：

```bash
rc-service bonjour-voice restart
```

### 第 5 步：通过 Web 控制台完成配置

浏览器打开 `http://<设备IP>/`：
1. **大模型与 ASR**：填写 OpenAI 兼容接口。推荐硅基流动 `https://api.siliconflow.cn/v1`（LLM 选 `Qwen/Qwen2.5-7B-Instruct`，ASR 选 `FunAudioLLM/SenseVoiceSmall`）。若 `ASR URL` 留空，将自动使用本地离线 Vosk，不会卡顿。
2. **Home Assistant**：填写 HA 地址、长期访问令牌、空调/传感器实体 ID、`media_player_id`（如 `media_player.bonjour`）及可选的 `ma_url`。
3. **时钟显示**：设置显示城市、经纬度、夜间自动调光与手动亮度。
4. **Wi-Fi 管理**：可扫描并切换家庭 Wi-Fi。

### 回退原厂安卓系统

如需恢复原厂安卓启动，从 **Releases** 下载 `stock_boot.img` 写回 `/dev/mmcblk0p6` 即可：

```bash
dd if=/tmp/stock_boot.img of=/dev/mmcblk0p6 bs=4096 && sync && reboot
```

---

## Home Assistant / Music Assistant 对接指南

1. 在 Home Assistant 应用商店安装 **Music Assistant（正式稳定版）** 并启动。
2. 进入 Music Assistant → **设置 → 播放器提供程序 → + 添加 → Squeezelite**：
   - 若提示 `JSON-RPC CLI port 9000 is not available`，通常是被 Portainer 占用：可停用 Portainer（`ha addons stop 7eca76cc_portainer-zh-wg`），或在添加 Squeezelite 时将 CLI 端口改为 `9001`（或 `0` 关闭）。
   - 启用后设备会自动通过 `3483` 端口注册为 **`Bonjour`** 播放器。
3. 在 Home Assistant → **设置 → 设备与服务 → 添加集成 → `Music Assistant`**，完成后 HA 会生成 `media_player.bonjour` 与 `music_assistant.play_media` 服务。
4. **添加免费中文音乐源（可选）**：
   - **本地媒体**：在 Music Assistant 中添加 `Filesystem (local disk)` 指向 `/media`。
   - **免费网络电台**：添加 `RadioBrowser`。
   - **网易云音乐**：在 HAOS 部署增强版 API 容器（避免老版 `binaryify` 触发 `-460` 风控）：
     ```bash
     docker run -d --name netease-api --restart unless-stopped -p 3000:3000 moefurina/ncm-api:latest
     ```
     然后在 Music Assistant 中添加 `NetEase Cloud Music`（地址 `http://127.0.0.1:3000`），用普通免费账号扫码登录即可。

---

## 配置文件说明

- `/etc/bonjour_ai.json`：`llm_url`、`llm_key`、`llm_model`、`asr_url`、`asr_key`、`asr_model`、`tts_voice`、`wake_enabled`、`wake_words`、`system_prompt`
- `/etc/bonjour_ha.json`：`url`、`token`、`climate_id`、`eco_switch_id`、`power_id`、`pm25_id`、`media_player_id`、`ma_url`（可选 `weather_id` / `temp_id` / `hum_id` 切换为 HA 天气源）
- `/etc/bonjour_clock.json`：`city`、`lat`、`lon`、`auto_night`、`manual_brightness`

---

## 常见问题

- **Q：Bonjour 本身有温湿度传感器吗？**
  - 没有。设备硬件上仅有 `battery`（hwmon）、`iqs263`（接近/按键）、`gt82x`（触摸屏）与 `sunxi-ths`（SoC 内部温度）。环境温湿度默认通过 Open-Meteo 按经纬度获取，也可在 `bonjour_ha.json` 中显式指定 HA 温湿度传感器。
- **Q：为什么网易云音乐提示 `The requested media item could not be found`？**
  - 检查 `netease-api` 日志是否报 `-460`（网络环境存在风险）。请使用新版增强版镜像 `moefurina/ncm-api:latest` 而非已停止维护的 `binaryify/netease_cloud_music_api`。
- **Q：语音说「播放」后没反应，LLM 却回复「好的，开始播放」？**
  - 确保运行的是本仓库最新的 `bin/bonjour_voice.py`：已放宽 VAD 停顿至 `1.05s`，并兼容纯「播放」指令与 `music_assistant.play_media` 的 `media_type` / `enqueue` 参数。
