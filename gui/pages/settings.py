from __future__ import annotations

import os

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    LineEdit,
    PushButton,
    ScrollArea,
    SettingCardGroup,
    SpinBox,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TitleLabel,
)

from agent.craft_service import PROJECT_ROOT
from gui.state import AppState
from gui.theme import surface_palette


class SettingsRowCard(CardWidget):
    """统一风格的横向设置项卡片。"""

    def __init__(self, title: str, desc: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(48)
        self.h_layout = QHBoxLayout(self)
        self.h_layout.setContentsMargins(16, 7, 16, 7)
        self.h_layout.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(1)
        self.title_lbl = StrongBodyLabel(title, self)
        self.desc_lbl = CaptionLabel(desc, self)
        self.desc_lbl.setWordWrap(True)
        left.addWidget(self.title_lbl)
        left.addWidget(self.desc_lbl)
        self.h_layout.addLayout(left, 1)

    def add_control(self, widget: QWidget) -> None:
        self.h_layout.addWidget(widget)

    def refresh_theme(self) -> None:
        pal = surface_palette()
        self.desc_lbl.setStyleSheet(f"color: {pal['muted']};")


class SettingsPage(ScrollArea):
    """自动化参数、满仓通知与界面外观设置页。"""

    theme_changed = Signal(str)  # dark | light | auto
    replay_onboarding_requested = Signal()

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setObjectName("settingsPage")
        self.setWidgetResizable(True)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        container = QWidget(self)
        container.setStyleSheet("background: transparent;")
        self.setWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(22, 14, 22, 16)
        layout.setSpacing(10)

        layout.addWidget(SubtitleLabel("系统设置", container))
        self._cards: list[SettingsRowCard] = []

        # === Group 1: Automation & Controller ===
        grp_auto = SettingCardGroup("自动化与控制器", container)

        if self.state.is_release_mode:
            c_ctrl = SettingsRowCard("运行方式", "推荐使用后台云游戏外壳，不占用键鼠；也可切换为本地游戏客户端", container)
            self.combo_ctrl = ComboBox(c_ctrl)
            self.combo_ctrl.addItems(["后台云游戏外壳 (推荐)", "本地游戏客户端"])
            self.combo_ctrl.setFixedWidth(210)
        else:
            c_ctrl = SettingsRowCard("控制器后端", "自动模式：prod 使用 Win32 后台外壳，dev 使用 CDP 远程调试", container)
            self.combo_ctrl = ComboBox(c_ctrl)
            self.combo_ctrl.addItems(["自动 (推荐)", "cloud (Win32 后台外壳)", "cdp (远程调试端口)", "native (本地客户端)"])
            self.combo_ctrl.setFixedWidth(210)
        c_ctrl.add_control(self.combo_ctrl)
        grp_auto.addSettingCard(c_ctrl)
        self._cards.append(c_ctrl)

        self.spin_cdp = SpinBox(container)
        self.spin_cdp.setRange(1024, 65535)
        self.spin_cdp.setFixedWidth(140)
        if not self.state.is_release_mode:
            c_cdp = SettingsRowCard("DEV 调试端口 (CDP)", "配合 launch_cloud_shell.py --env dev 使用的本地端口", container)
            c_cdp.add_control(self.spin_cdp)
            grp_auto.addSettingCard(c_cdp)
            self._cards.append(c_cdp)
        else:
            self.spin_cdp.hide()

        c_auto_exit = SettingsRowCard(
            "等待期间自动退出云游戏（省时长）",
            "收菜制造后若距下次完工 ≥ 10 分钟，自动退出云游戏省时长，并在完工前 2.5 分钟自动重启收菜",
            container,
        )
        self.sw_auto_exit = SwitchButton(c_auto_exit)
        c_auto_exit.add_control(self.sw_auto_exit)
        grp_auto.addSettingCard(c_auto_exit)
        self._cards.append(c_auto_exit)

        c_keep = SettingsRowCard("云游戏保活间隔（秒）", "短时等待或未开启自动退出时定期发送后台悬停，防止云游戏闲置断线", container)
        self.spin_keepalive = SpinBox(c_keep)
        self.spin_keepalive.setRange(30, 1800)
        self.spin_keepalive.setSingleStep(30)
        self.spin_keepalive.setFixedWidth(140)
        c_keep.add_control(self.spin_keepalive)
        grp_auto.addSettingCard(c_keep)
        self._cards.append(c_keep)

        c_retry = SettingsRowCard("满仓后复检间隔（秒）", "所有可操作制造台均因仓库空间不足暂停时的休眠复检周期", container)
        self.spin_retry = SpinBox(c_retry)
        self.spin_retry.setRange(60, 7200)
        self.spin_retry.setSingleStep(300)
        self.spin_retry.setFixedWidth(140)
        c_retry.add_control(self.spin_retry)
        grp_auto.addSettingCard(c_retry)
        self._cards.append(c_retry)

        c_guard = SettingsRowCard(
            "一键补齐价格风控熔断（上限% / 保底净利）",
            "联机利润模式下，实测补齐总价超过估算成本上限（0%=关闭）或溢价后净利低于保底值时，自动按 Esc 跳过防亏损下单",
            container,
        )
        self.spin_price_guard = SpinBox(c_guard)
        self.spin_price_guard.setRange(0, 300)
        self.spin_price_guard.setSingleStep(5)
        self.spin_price_guard.setSuffix("%")
        self.spin_price_guard.setToolTip("允许的最高补齐总价 / 估算成本百分比（0% 表示关闭比例上限）")
        self.spin_price_guard.setFixedWidth(120)

        self.spin_min_profit = SpinBox(c_guard)
        self.spin_min_profit.setRange(-500000, 5000000)
        self.spin_min_profit.setSingleStep(5000)
        self.spin_min_profit.setToolTip("材料溢价后的保底预估净利下限（哈夫币）")
        self.spin_min_profit.setFixedWidth(145)

        c_guard.add_control(self.spin_price_guard)
        c_guard.add_control(self.spin_min_profit)
        grp_auto.addSettingCard(c_guard)
        self._cards.append(c_guard)

        self.sw_draw = SwitchButton(container)
        if not self.state.is_release_mode:
            c_draw = SettingsRowCard("保存识别可视化调试图", "开启后将把每次 OCR/模板匹配标注图写入 debug/<env>/vision/", container)
            c_draw.add_control(self.sw_draw)
            grp_auto.addSettingCard(c_draw)
            self._cards.append(c_draw)
        else:
            self.sw_draw.hide()

        layout.addWidget(grp_auto)

        # === Group 2: Stash Alert Notification (Plan A) ===
        grp_notify = SettingCardGroup("满仓告警通知（安全方案 A · 绝不自动售卖）", container)

        c_wh = SettingsRowCard("Webhook 推送地址", "兼容飞书 / 钉钉 / 企业微信 / 通用 JSON Webhook，仓库满时立即推送提醒", container)
        self.edit_webhook = LineEdit(c_wh)
        self.edit_webhook.setPlaceholderText("https://open.feishu.cn/open-apis/bot/v2/hook/...")
        self.edit_webhook.setMinimumWidth(320)
        self.btn_test_wh = PushButton(FluentIcon.SEND, "发送测试", c_wh)
        c_wh.add_control(self.edit_webhook)
        c_wh.add_control(self.btn_test_wh)
        grp_notify.addSettingCard(c_wh)
        self._cards.append(c_wh)

        layout.addWidget(grp_notify)

        # === Group 3: Appearance, Tray & Update ===
        grp_ui = SettingCardGroup("外观、托盘与软件更新", container)

        c_theme = SettingsRowCard("界面主题模式", "支持 Windows 11 原生深色 / 浅色与跟随系统主题", container)
        self.combo_theme = ComboBox(c_theme)
        self.combo_theme.addItems(["深色模式 (推荐)", "浅色模式", "跟随系统"])
        self.combo_theme.setFixedWidth(180)
        c_theme.add_control(self.combo_theme)
        grp_ui.addSettingCard(c_theme)
        self._cards.append(c_theme)

        c_tray = SettingsRowCard(
            "点击关闭按钮时的行为",
            "可选择每次询问、驻留后台系统托盘或直接退出应用",
            container,
        )
        self.combo_close_action = ComboBox(c_tray)
        self.combo_close_action.addItems(["每次询问 (默认)", "驻留后台托盘", "直接退出应用"])
        self.combo_close_action.setFixedWidth(180)
        c_tray.add_control(self.combo_close_action)
        grp_ui.addSettingCard(c_tray)
        self._cards.append(c_tray)

        c_upd = SettingsRowCard(
            f"软件更新（当前 v{self.state.current_version}）",
            "自动检测 GitHub 新版本；便携版优先下载约 1-2 MB 增量热更包，保留个人配置与云游戏登录态",
            container,
        )
        self.chk_auto_update = CheckBox("启动检查", c_upd)
        self.combo_mirror = ComboBox(c_upd)
        self.combo_mirror.addItems(["自动加速 (推荐)", "GitHub 直连"])
        self.combo_mirror.setFixedWidth(145)
        self.btn_check_update = PushButton(FluentIcon.SYNC, "检查更新", c_upd)
        c_upd.add_control(self.chk_auto_update)
        c_upd.add_control(self.combo_mirror)
        c_upd.add_control(self.btn_check_update)
        grp_ui.addSettingCard(c_upd)
        self._cards.append(c_upd)

        layout.addWidget(grp_ui)

        # Shortcuts + Auto-save status bar
        bot = QHBoxLayout()
        bot.setSpacing(10)
        self.btn_open_root = PushButton(FluentIcon.FOLDER, "打开项目目录", container)
        self.btn_open_caps = PushButton(FluentIcon.PHOTO, "打开截图目录", container)
        self.btn_replay_guide = PushButton(FluentIcon.HELP, "新手引导", container)
        self.autosave_hint = CaptionLabel("所有设置修改后自动保存", container)
        bot.addWidget(self.btn_open_root)
        bot.addWidget(self.btn_open_caps)
        bot.addWidget(self.btn_replay_guide)
        bot.addStretch(1)
        bot.addWidget(self.autosave_hint)
        layout.addLayout(bot)
        layout.addStretch(1)

        self._loading = False
        self._user_cfg_timer = QTimer(self)
        self._user_cfg_timer.setSingleShot(True)
        self._user_cfg_timer.setInterval(400)
        self._user_cfg_timer.timeout.connect(self._flush_user_config)

        self._cdp_timer = QTimer(self)
        self._cdp_timer.setSingleShot(True)
        self._cdp_timer.setInterval(350)
        self._cdp_timer.timeout.connect(self._flush_cdp_port)

        self._hint_reset_timer = QTimer(self)
        self._hint_reset_timer.setSingleShot(True)
        self._hint_reset_timer.setInterval(2000)
        self._hint_reset_timer.timeout.connect(self._reset_autosave_hint)

        self._load_values()
        self._connect_signals()
        self.refresh_theme()

    def _load_values(self) -> None:
        self._loading = True
        try:
            gs = self.state.gui_settings
            ucfg = self.state.get_user_config()

            if self.state.is_release_mode:
                self.combo_ctrl.setCurrentIndex(1 if str(gs.get("controller", "auto")) == "native" else 0)
            else:
                ctrl_map = {"auto": 0, "cloud": 1, "cdp": 2, "native": 3}
                self.combo_ctrl.setCurrentIndex(ctrl_map.get(str(gs.get("controller", "auto")), 0))
            self.spin_cdp.setValue(int(gs.get("cdp_port", 9229)))
            self.sw_draw.setChecked(bool(gs.get("save_draw", False)))

            theme_map = {"dark": 0, "light": 1, "auto": 2}
            self.combo_theme.setCurrentIndex(theme_map.get(str(gs.get("theme", "dark")), 0))
            self._sync_close_action_combo(gs)
            self.chk_auto_update.setChecked(bool(gs.get("auto_check_update", True)))
            self.combo_mirror.setCurrentIndex(1 if str(gs.get("update_mirror_mode", "auto")) == "direct" else 0)

            self.sw_auto_exit.setChecked(bool(ucfg.get("auto_exit_cloud_on_wait", True)))
            self.spin_keepalive.setValue(int(ucfg.get("cloud_keepalive_interval") or 180))
            self.spin_retry.setValue(int(ucfg.get("stash_full_retry_interval") or 1800))
            raw_ratio = ucfg.get("price_guard_max_cost_ratio", 1.25)
            guard_pct = int(round(float(raw_ratio) * 100)) if raw_ratio is not None else 125
            self.spin_price_guard.setValue(max(0, min(300, guard_pct)))
            raw_min_profit = ucfg.get("price_guard_min_profit", 0)
            min_profit_val = int(round(float(raw_min_profit))) if raw_min_profit is not None else 0
            self.spin_min_profit.setValue(max(-500000, min(5000000, min_profit_val)))
            self.edit_webhook.setText(str(ucfg.get("notify_webhook_url") or ""))
        finally:
            self._loading = False

    def _connect_signals(self) -> None:
        self.combo_ctrl.currentIndexChanged.connect(self._on_ctrl_changed)
        self.spin_cdp.valueChanged.connect(self._schedule_cdp_save)
        self.sw_draw.checkedChanged.connect(self._on_draw_changed)

        self.sw_auto_exit.checkedChanged.connect(self._flush_user_config)
        self.spin_keepalive.valueChanged.connect(self._schedule_user_cfg_save)
        self.spin_retry.valueChanged.connect(self._schedule_user_cfg_save)
        self.spin_price_guard.valueChanged.connect(self._schedule_user_cfg_save)
        self.spin_min_profit.valueChanged.connect(self._schedule_user_cfg_save)
        self.edit_webhook.textChanged.connect(self._schedule_user_cfg_save)
        self.edit_webhook.editingFinished.connect(self._flush_user_config)
        self.btn_test_wh.clicked.connect(lambda: self.state.test_webhook(self.edit_webhook.text()))

        self.combo_theme.currentIndexChanged.connect(self._on_theme_selected)
        self.combo_close_action.currentIndexChanged.connect(self._on_close_action_selected)
        self.chk_auto_update.stateChanged.connect(self._on_auto_update_toggled)
        self.combo_mirror.currentIndexChanged.connect(self._on_mirror_selected)
        self.btn_check_update.clicked.connect(self._on_manual_check_update)
        self.state.update_check_finished.connect(self._on_update_check_done)
        self.state.update_check_failed.connect(self._on_update_check_done)
        self.state.settings_updated.connect(self._sync_close_action_combo)

        self.btn_open_root.clicked.connect(lambda: os.startfile(str(PROJECT_ROOT)))
        self.btn_open_caps.clicked.connect(self._open_captures_dir)
        self.btn_replay_guide.clicked.connect(self.replay_onboarding_requested.emit)

    def _mark_saved(self) -> None:
        self.autosave_hint.setText("✓ 已自动保存")
        self.autosave_hint.setStyleSheet("color: #34D399; font-weight: 600;")
        self._hint_reset_timer.start()

    def _reset_autosave_hint(self) -> None:
        pal = surface_palette()
        self.autosave_hint.setText("所有设置修改后自动保存")
        self.autosave_hint.setStyleSheet(f"color: {pal['muted']};")

    def _sync_close_action_combo(self, gs: dict) -> None:
        close_map = {"ask": 0, "tray": 1, "exit": 2}
        idx = close_map.get(str(gs.get("close_action", "ask")), 0)
        self.combo_close_action.blockSignals(True)
        self.combo_close_action.setCurrentIndex(idx)
        self.combo_close_action.blockSignals(False)

    def _on_ctrl_changed(self, idx: int) -> None:
        if self._loading:
            return
        if self.state.is_release_mode:
            ctrl = "native" if idx == 1 else "cloud"
        else:
            ctrl = {0: "auto", 1: "cloud", 2: "cdp", 3: "native"}.get(idx, "auto")
        self.state.save_gui_settings({"controller": ctrl})
        self._mark_saved()

    def _schedule_cdp_save(self, _val: int) -> None:
        if self._loading:
            return
        self._cdp_timer.start()

    def _flush_cdp_port(self) -> None:
        if self._loading:
            return
        self.state.save_gui_settings({"cdp_port": int(self.spin_cdp.value())})
        self._mark_saved()

    def _on_draw_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.state.save_gui_settings({"save_draw": bool(checked)})
        self._mark_saved()

    def _schedule_user_cfg_save(self, *_args) -> None:
        if self._loading:
            return
        self._user_cfg_timer.start()

    def _flush_user_config(self) -> None:
        if self._loading:
            return
        self._user_cfg_timer.stop()
        self.state.save_user_config_fields(
            {
                "auto_exit_cloud_on_wait": bool(self.sw_auto_exit.isChecked()),
                "cloud_keepalive_interval": int(self.spin_keepalive.value()),
                "stash_full_retry_interval": int(self.spin_retry.value()),
                "price_guard_max_cost_ratio": round(int(self.spin_price_guard.value()) / 100.0, 2),
                "price_guard_min_profit": int(self.spin_min_profit.value()),
                "notify_webhook_url": self.edit_webhook.text().strip(),
            }
        )
        self._mark_saved()

    def _on_close_action_selected(self, idx: int) -> None:
        if self._loading:
            return
        action = {0: "ask", 1: "tray", 2: "exit"}.get(idx, "ask")
        self.state.save_gui_settings({"close_action": action})
        self._mark_saved()

    def _on_auto_update_toggled(self, _state: int) -> None:
        if self._loading:
            return
        self.state.save_gui_settings({"auto_check_update": bool(self.chk_auto_update.isChecked())})
        self._mark_saved()

    def _on_mirror_selected(self, idx: int) -> None:
        if self._loading:
            return
        mode = "direct" if idx == 1 else "auto"
        self.state.save_gui_settings({"update_mirror_mode": mode})
        self._mark_saved()

    def _on_manual_check_update(self) -> None:
        self.btn_check_update.setEnabled(False)
        self.btn_check_update.setText("检查中...")
        self.state.check_for_updates(manual=True)

    def _on_update_check_done(self, *_args) -> None:
        self.btn_check_update.setEnabled(True)
        self.btn_check_update.setText("检查更新")

    def refresh_theme(self) -> None:
        for c in self._cards:
            c.refresh_theme()
        self._reset_autosave_hint()

    def _on_theme_selected(self, idx: int) -> None:
        if self._loading:
            return
        mode = {0: "dark", 1: "light", 2: "auto"}.get(idx, "dark")
        self.state.save_gui_settings({"theme": mode})
        self.theme_changed.emit(mode)
        self._mark_saved()

    def _open_captures_dir(self) -> None:
        env = str(self.state.gui_settings.get("env", "prod"))
        target = PROJECT_ROOT / "captures" / ("dev" if env == "dev" else "")
        target.mkdir(parents=True, exist_ok=True)
        os.startfile(str(target))
