from __future__ import annotations

import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QHBoxLayout, QTextBrowser, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    MessageBoxBase,
    ProgressBar,
    PushButton,
    SubtitleLabel,
)

from agent.updater import (
    UpdateInfo,
    format_bytes,
    prepare_and_download_update,
)
from gui.theme import surface_palette


class UpdateDownloadWorker(QThread):
    progress_changed = Signal(int, int, str)  # downloaded, total, status_text
    ready_to_apply = Signal(str, str)  # apply_mode, payload_path
    failed = Signal(str)

    def __init__(
        self,
        info: UpdateInfo,
        mirror_mode: str = "auto",
        custom_mirror: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.info = info
        self.mirror_mode = mirror_mode
        self.custom_mirror = custom_mirror
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            mode, payload = prepare_and_download_update(
                self.info,
                mirror_mode=self.mirror_mode,
                custom_mirror=self.custom_mirror,
                progress_cb=lambda d, t, msg: self.progress_changed.emit(int(d), int(t), str(msg)),
                cancel_check=lambda: self._cancelled,
            )
            self.ready_to_apply.emit(mode, str(payload))
        except Exception as exc:
            self.failed.emit(str(exc))


class UpdateDialog(MessageBoxBase):
    """Windows 11 Fluent 风格的自动更新弹窗（展示更新日志、下载进度与一键热更新）。"""

    apply_requested = Signal(str, str)  # apply_mode, payload_path

    def __init__(
        self,
        info: UpdateInfo,
        *,
        mirror_mode: str = "auto",
        custom_mirror: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.info = info
        self.mirror_mode = mirror_mode
        self.custom_mirror = custom_mirror
        self._worker: UpdateDownloadWorker | None = None
        self._downloading = False

        pal = surface_palette()

        self.title_lbl = SubtitleLabel(f"发现新版本 {info.tag_name}", self)

        pkg_desc = self._build_package_badge(info)
        self.meta_lbl = CaptionLabel(
            f"当前版本：v{info.current_version}  →  最新版本：{info.tag_name}   |   {pkg_desc}",
            self,
        )
        self.meta_lbl.setStyleSheet(f"color: {pal['muted']};")

        self.notes_view = QTextBrowser(self)
        self.notes_view.setOpenExternalLinks(True)
        self.notes_view.setMinimumHeight(230)
        self.notes_view.setMaximumHeight(320)
        self.notes_view.setStyleSheet(
            f"QTextBrowser {{ background: {pal['log_bg']}; color: {pal['log_fg']}; "
            f"border: 1px solid {pal['subtle_border']}; border-radius: 8px; padding: 10px; "
            f"font-size: 13px; }}"
        )
        notes_md = info.release_notes.strip() or f"### {info.release_name}\n\n已发布新版本，点击下方按钮即可更新。"
        self.notes_view.setMarkdown(notes_md)

        # 下载进度区（点击更新后展开）
        self.progress_box = QWidget(self)
        p_lay = QVBoxLayout(self.progress_box)
        p_lay.setContentsMargins(0, 4, 0, 0)
        p_lay.setSpacing(6)
        self.status_lbl = BodyLabel("", self.progress_box)
        self.progress_bar = ProgressBar(self.progress_box)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        p_lay.addWidget(self.status_lbl)
        p_lay.addWidget(self.progress_bar)
        self.progress_box.hide()

        # 辅助操作行
        extra_row = QHBoxLayout()
        extra_row.setContentsMargins(0, 0, 0, 0)
        self.btn_open_web = PushButton(FluentIcon.GLOBE, "在浏览器查看发布页", self)
        self.btn_open_web.clicked.connect(lambda: webbrowser.open(info.html_url))
        extra_row.addWidget(self.btn_open_web)
        extra_row.addStretch(1)

        if info.install_mode == "portable":
            tip = CaptionLabel("强制 SHA-256 校验 · 失败自动回滚 · 保留配置与云游戏登录态", self)
        elif info.install_mode == "installer":
            tip = CaptionLabel("强制 SHA-256 校验后静默覆盖升级，保留个人配置", self)
        else:
            tip = CaptionLabel("当前为源码开发环境，建议 git pull 或在浏览器下载", self)
        tip.setStyleSheet(f"color: {pal['muted']};")
        extra_row.addWidget(tip)

        self.viewLayout.setSpacing(10)
        self.viewLayout.addWidget(self.title_lbl)
        self.viewLayout.addWidget(self.meta_lbl)
        self.viewLayout.addWidget(self.notes_view)
        self.viewLayout.addWidget(self.progress_box)
        self.viewLayout.addLayout(extra_row)

        if info.install_mode == "dev" or info.preferred_asset is None:
            self.yesButton.setText("前往下载页面")
        else:
            self.yesButton.setText("立即下载并更新")
        self.cancelButton.setText("稍后再说")
        self.widget.setMinimumWidth(560)

        # 接管确认/取消点击逻辑，支持在弹窗内完成异步下载
        try:
            self.yesButton.clicked.disconnect()
        except Exception:
            pass
        try:
            self.cancelButton.clicked.disconnect()
        except Exception:
            pass
        self.yesButton.clicked.connect(self._on_yes_clicked)
        self.cancelButton.clicked.connect(self._on_cancel_clicked)

    @staticmethod
    def _build_package_badge(info: UpdateInfo) -> str:
        if info.install_mode == "dev":
            return "源码开发模式"
        if info.preferred_asset is None:
            return "暂未附带安装包"
        size_txt = format_bytes(info.preferred_asset.size)
        if info.package_kind == "app_update":
            return f"快速增量热更 · {size_txt}"
        if info.package_kind == "installer":
            return f"安装版覆盖升级 · {size_txt}"
        return f"便携版全量更新 · {size_txt}"

    def _on_yes_clicked(self) -> None:
        if self._downloading:
            return
        if self.info.install_mode == "dev" or self.info.preferred_asset is None:
            webbrowser.open(self.info.html_url)
            self.accept()
            return

        self._downloading = True
        self.yesButton.setEnabled(False)
        self.yesButton.setText("正在下载...")
        self.cancelButton.setText("取消下载")
        self.progress_box.show()
        self.progress_bar.setRange(0, 0)  # indeterminate until total size known
        self.status_lbl.setText("正在连接下载线路...")

        worker = UpdateDownloadWorker(
            self.info,
            mirror_mode=self.mirror_mode,
            custom_mirror=self.custom_mirror,
            parent=self,
        )
        worker.progress_changed.connect(self._on_progress)
        worker.ready_to_apply.connect(self._on_ready_to_apply)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        worker.start()

    def _on_cancel_clicked(self) -> None:
        if self._downloading and self._worker is not None:
            self._worker.cancel()
            self.status_lbl.setText("正在取消下载...")
            self.cancelButton.setEnabled(False)
            return
        self.reject()

    def _on_progress(self, downloaded: int, total: int, status_text: str) -> None:
        if total > 0:
            if self.progress_bar.maximum() == 0:
                self.progress_bar.setRange(0, 100)
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.progress_bar.setValue(pct)
            if total > 1024:
                self.status_lbl.setText(f"{status_text}  {format_bytes(downloaded)} / {format_bytes(total)} ({pct}%)")
            else:
                self.status_lbl.setText(status_text)
        else:
            if self.progress_bar.maximum() != 0:
                self.progress_bar.setRange(0, 0)
            self.status_lbl.setText(status_text)

    def _on_ready_to_apply(self, apply_mode: str, payload_path: str) -> None:
        self._downloading = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.status_lbl.setText("校验通过，正在重启并应用更新...")
        self.apply_requested.emit(apply_mode, payload_path)
        self.accept()

    def _on_failed(self, err: str) -> None:
        self._downloading = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_lbl.setText(f"更新失败：{err}")
        self.yesButton.setEnabled(True)
        self.yesButton.setText("重试更新")
        self.cancelButton.setEnabled(True)
        self.cancelButton.setText("关闭")
