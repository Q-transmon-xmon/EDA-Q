"""Project operations shared by menus, shortcuts, canvas and inspector."""

import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from edaq.layout.project import LayoutProject

from . import _dialogs
from ._document import MODELS, Document, logical_snapshot
from ._i18n import tr
from ._jobs import Job, studies_dir
from ._recovery import Recovery

if TYPE_CHECKING:
    from ._study_view import StudyWindow
    from ._window import Window


class Editor:
    """Own the live document and jobs independently of the presentation widgets."""

    def __init__(self, ui: "Window", doc: Document):
        self.ui = ui
        self.recovery = Recovery()
        self.doc = doc
        self.pdk_path = ""
        self.klayout = (
            os.environ.get("EDAQ_KLAYOUT_EXECUTABLE", "")
            or shutil.which("klayout")
            or shutil.which("klayout_app")
            or ""
        )
        self.job: Job | None = None
        self.study: StudyWindow | None = None
        self.calibrations: dict = {}
        self.last_review: dict | None = None
        self.last_output: str | None = None
        self._closing = False

    def warn(self, message):
        self.ui.message(str(message), True)
        QMessageBox.warning(self.ui, "EDA-Q", str(message))

    def title(self):
        d = self.doc
        name = d.project.document["name"]
        path = d.path or tr("未保存")
        self.ui.setWindowTitle(
            f"{'* ' if d.dirty else ''}{name}    ·    {d.profile}    —    EDA-Q    |    {path}"
        )
        self.ui.project_label.setText(name + "   /   " + d.profile)
        self.ui.undo_action.setEnabled(bool(d.past))
        self.ui.redo_action.setEnabled(bool(d.future))
        self.ui.undo_b.setEnabled(bool(d.past))
        self.ui.redo_b.setEnabled(bool(d.future))
        self.ui.auto_action.setEnabled("placement_m" in d.spec)
        if not self.recovery.sync(d):
            self.ui.setWindowTitle(self.ui.windowTitle() + tr("   ·   快照写入失败，请手动保存"))

    def confirm_changes(self):
        if not self.doc.dirty:
            return True
        answer = QMessageBox.question(
            self.ui,
            tr("未保存的编辑"),
            tr("是否保存当前工程？"),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def close(self, event):
        if self._closing:
            if self.job:
                event.ignore()
            else:
                event.accept()
            return
        if (
            self.job
            and QMessageBox.question(
                self.ui,
                tr("任务仍在运行"),
                tr("取消后台任务并关闭窗口？"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            event.ignore()
            return
        if not self.confirm_changes():
            event.ignore()
            return
        try:
            self.recovery.clear()
        except OSError as exc:
            self.warn(exc)
        self._closing = True
        if self.job:
            job = self.job
            job.done.connect(lambda _: self.ui.close())
            self.ui.setEnabled(False)
            event.ignore()
            job.cancel()
            return
        event.accept()

    def replace_document(self, doc):
        if not self.confirm_changes():
            return
        if self.job:
            self.job.cancel()
        self.doc = doc
        self.calibrations.clear()
        self.last_output = None
        self.ui.folder_action.setEnabled(False)
        self.last_review = None
        self.ui.review.previous = None
        self.ui.canvas.selected = next(iter(doc.project.document["topology"]["nodes"]))
        self.refresh(reset=True)
        self.ui.show_plane("both")
        self.ui.message(tr("拓扑已加载   ·   F5 生成物理版图"))

    def new_doc(self):
        d = _dialogs.new_project(self.ui)
        if d:
            d.saved = None
            self.replace_document(d)

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self.ui,
            tr("打开布局工程"),
            str(self.doc.path.parent if self.doc.path else Path.home()),
            tr("EDA-Q 工程 (*.json)"),
        )
        if path:
            self.open_path(path)

    def open_path(self, path, profile=None):
        try:
            project = LayoutProject.load(path)
            if not profile:
                options = [
                    k for k, v in project.document["profiles"].items() if v.get("backend") in MODELS
                ]
                if len(options) > 1:
                    profile, ok = QInputDialog.getItem(
                        self.ui, tr("选择配置"), tr("本次使用的工艺配置"), options, 0, False
                    )
                    if not ok:
                        return
            doc = Document(project, profile, path)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            OverflowError,
            OSError,
            ImportError,
            RuntimeError,
        ) as exc:
            self.warn(tr("无法打开工程。当前工程已保留。\n{}", exc))
            return
        self.replace_document(doc)

    def save(self, ask=False, single=False):
        doc = self.doc
        path = doc.path
        if ask or not path:
            name = doc.project.document["name"] + ("_" + doc.profile if single else "") + ".json"
            target, _ = QFileDialog.getSaveFileName(
                self.ui,
                tr("另存当前配置") if single else tr("保存布局工程"),
                str((path.parent if path else Path.home()) / name),
                tr("EDA-Q 工程 (*.json)"),
            )
            if not target:
                return False
            path = Path(target)
            if not path.suffix:
                path = path.with_suffix(".json")
        try:
            if single:
                if doc.path and doc.path.resolve() == path.resolve():
                    raise ValueError(tr("请为独立配置选择新的文件名"))
                data = doc.project.document
                data["profiles"] = {doc.profile: doc.spec}
                doc = Document(LayoutProject(data), doc.profile)
            doc.save(path)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.warn(tr("保存失败，修改仍在内存中。\n{}", exc))
            return False
        if single:
            self.last_review = None
            self.ui.review.previous = None
            self.doc = doc
            self.refresh(reset=True)
        self.title()
        self.ui.message(tr("已保存   ·   ") + str(path))
        return True

    def apply_change(self, fn, stay=False):
        revision = self.doc.revision
        try:
            selection = fn()
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
            self.ui.message(str(exc), True)
            return
        if self.doc.revision == revision:
            return
        if isinstance(selection, str):
            self.ui.canvas.selected = selection
        tool = self.ui.canvas.tool
        self.refresh()
        if stay and tool in ("add", "connect"):
            self.ui.choose_tool(tool)
        self.ui.message(
            tr("修改已应用   ·   F5 重新生成版图")
            if "placement_m" not in self.doc.spec
            else tr("已使用手动位置   ·   F5 重新生成版图")
        )

    def edit(self, op, name="", point=None, other=""):
        self.apply_change(lambda: self.doc.edit(op, name, point, other), True)

    def history(self, redo=False):
        self.apply_change(lambda: self.doc.history(redo))

    def delete_selected(self):
        c = self.ui.canvas
        if c.mode != "graph" or self.ui.in_structure():
            self.ui.message(tr("请切换到逻辑拓扑删除节点或耦合边"), True)
            return
        self.edit("delete", c.selected)

    def choose_pdk(self):
        path = QFileDialog.getExistingDirectory(
            self.ui, tr("选择包含 qfoundry 子目录的 PDK 根目录"), self.pdk_path
        )
        if path and path != self.pdk_path:
            self.pdk_path = path
            if self.doc.spec["backend"] == "qfoundry":
                self.doc.revision += 1
                self.refresh()
            self.ui.message(tr("已设置本次会话的 QFoundry 根目录   ·   ") + path)

    def export(self):
        if not self.ui.data["size"]:
            self.ui.message(tr("请先生成当前版本的物理版图"), True)
            return
        folder = QFileDialog.getExistingDirectory(
            self.ui,
            tr("选择导出父目录，将自动新建交付子目录"),
            str(self.doc.path.parent if self.doc.path else Path.home()),
        )
        if folder:
            self.start_job(folder)

    def choose_klayout(self):
        path, _ = QFileDialog.getOpenFileName(
            self.ui,
            tr("选择 KLayout 主程序"),
            self.klayout or str(Path.home()),
            "KLayout (*.exe)" if os.name == "nt" else "KLayout (*)",
        )
        if path:
            self.klayout = path
            self.ui.message(tr("已指定本次运行的 KLayout 主程序"))
        return bool(path)

    def inspect_masks(self, external=False, drc=False):
        if self.job:
            return
        source = ""
        if external:
            source = QFileDialog.getExistingDirectory(
                self.ui,
                tr("选择要与当前设计对照的双片导出目录"),
                self.last_output or str(Path.home()),
            )
            if not source:
                return
        if drc:
            if self.doc.spec["backend"] != "qfoundry":
                self.ui.message(tr("参考工艺没有原厂 DRC"), True)
                return
            if not self.klayout and not self.choose_klayout():
                return
        self.start_job(review={"source": source, "executable": self.klayout if drc else ""})

    def repeat_review(self):
        if self.last_review is not None:
            request = self.last_review.copy()
            if request["executable"]:
                request["executable"] = self.klayout
            self.start_job(review=request)
        else:
            self.inspect_masks()

    def study_files(self):
        try:
            path = studies_dir()
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except (ValueError, OSError) as exc:
            self.warn(exc)

    def close_study(self):
        if self.study:
            self.study.hide()
            self.study.deleteLater()
            self.study = None

    def research(self, name=None):
        from ._study_view import StudyWindow

        if self.job and self.job.study and self.study:
            self.study.show()
            self.study.raise_()
            return
        if self.job:
            self.ui.message(tr("请等待当前任务结束或取消后再启动研究"))
            return
        name = name or self.ui.canvas.selected
        if name not in self.ui.items:
            self.ui.message(tr("请先选择一个器件"), True)
            return
        if not self.ui.data["size"]:
            self.start_job(open_study=name)
            return
        if self.study is None or self.study.name != name:
            self.close_study()
            self.study = StudyWindow(self.ui, name)
        self.study.show()
        self.study.raise_()
        self.study.activateWindow()

    def start_job(
        self,
        output=None,
        *,
        review=None,
        study=None,
        open_study=None,
        structure=False,
        structure_delivery=None,
    ):
        if self.job:
            return
        path = self.pdk_path if self.doc.spec["backend"] == "qfoundry" else ""
        try:
            job = Job(
                self.doc,
                path,
                output,
                self.ui,
                self.ui.data.get("pdk_revision"),
                review,
                study,
                structure,
                structure_delivery,
            )
            job.open_study = open_study
        except (ValueError, OSError) as exc:
            self.warn(exc)
            return
        self.job = job
        self.busy(True)
        self.ui.message(
            tr("正在导出双片掩膜并回读…") if output else tr("正在构建器件、布线并检查几何…")
        )
        if structure:
            self.ui.message(tr("正在后台构建三维结构…"))
        if study:
            self.ui.message(tr("正在后台分析   ·   ") + study["subject"]["name"])
        if review is not None:
            self.ui.message(
                tr("正在重建、回读双片掩膜并运行原厂 DRC…")
                if review["executable"]
                else tr("正在重建并逐层比较双片掩膜…")
            )
        job.done.connect(lambda result: self.completed(job, result))
        job.start()

    def completed(self, job, result):
        self.job = None
        if self._closing:
            return
        self.busy(False)
        if result.get("cleanup_error"):
            self.warn(tr("临时目录未能完全清理。\n") + result["cleanup_error"])
        if job.study is not None:
            if self.study and self.doc is job.doc and self.doc.revision == job.revision:
                self.study.completed(job, result)
            else:
                self.ui.message(tr("工程已变化，已丢弃旧版本分析结果"))
            return
        if result.get("cancelled"):
            self.ui.message(tr("任务已取消，工程保持不变"))
            return
        if result.get("output"):
            self.last_output = result["output"]
            self.ui.folder_action.setEnabled(True)
        if self.doc is not job.doc or self.doc.revision != job.revision:
            self.ui.message(
                tr("旧版本已导出   ·   ") + result["output"]
                if "output" in result
                else tr("编辑期间版本已变化，已丢弃旧版图。按 F5 重建。")
            )
            return
        if job.structure:
            view = self.ui.structure
            if result.get("error"):
                view.message(tr("三维结构生成失败：{}，可重试。", result["error"]))
                self.ui.message(tr("三维结构生成失败"))
                return
            scene = result.pop("structure")
            if not scene.get("handoff") and not self.ui.data["size"]:
                active = self.ui.in_structure()
                self.refresh(result, reset=True)
                if active:
                    self.ui.mode("layout")
                    self.ui.show_structure()
            view.install(scene)
            self.ui.message(tr("三维结构已就绪"))
            return
        if result.get("error") and job.review is not None:
            if self.ui.canvas.mode == "mask":
                self.ui.mode("layout")
            self.ui.review.invalidate()
            self.warn(tr("验证未完成，工程已保留，旧验证结果已失效。\n") + result["error"])
            return
        if result.get("error"):
            self.warn(
                tr("导出失败\n") + result["error"]
                if job.export
                else tr("版图生成失败，已保留原工程与编辑历史。\n") + result["error"]
            )
            return
        if job.export:
            self.ui.message(tr("GDS / OASIS 回读通过   ·   ") + result["output"])
            if self.ui.isActiveWindow() and self.ui.auto_open.isChecked():
                QDesktopServices.openUrl(QUrl.fromLocalFile(result["output"]))
            return
        if "review" in result:
            report = result.pop("review")
            paths = result.pop("display_paths")
            archive = result.pop("archive")
            self.refresh(result, reset=True)
            self.last_review = job.review
            self.ui.review.install(report, paths, archive, job.review["source"])
            self.busy(False)
            self.ui.message(
                (
                    tr("已完成回读  ·  {} 条问题  ·  双击定位", len(report["issues"]))
                    if report["issues"]
                    else tr("掩膜差集为空  ·  连通性回读通过")
                ),
                bool(report["issues"]),
            )
            return
        self.refresh(result, reset=True)
        self.ui.bottom_mode("check")
        self.ui.message(tr("几何检查通过   ·   正金属预览，未运行原厂 DRC"))
        if job.open_study:
            self.research(job.open_study)

    def busy(self, on):
        if self.study:
            self.study.busy(on)
        for action in self.ui.review_actions:
            action.setEnabled(not on)
        for action in self.ui.drc_actions:
            action.setEnabled(not on and self.doc.spec["backend"] == "qfoundry")
        self.ui.repeat_action.setEnabled(not on and self.last_review is not None)
        self.ui.run_stack.setCurrentIndex(int(on))
        self.ui.build_action.setEnabled(not on)
        self.ui.stop_action.setEnabled(on)
        self.ui.export_action.setEnabled(not on and bool(self.ui.data["size"]))
        self.ui.export_button.setEnabled(self.ui.export_action.isEnabled())

    def cancel_job(self):
        if self.job:
            self.ui.message(tr("正在取消后台任务…"))
            self.job.cancel()

    def refresh(self, data=None, reset=False):
        self.close_study()
        self.ui.review.invalidate()
        self.ui.structure.invalidate()
        self.ui._projected_selection = None
        self.ui.data = data or logical_snapshot(self.doc.project.document, self.doc.profile)
        self.ui.items = self.ui.data["items"]
        self.ui.canvas.load_data(self.ui.data, reset)
        self.ui.rebuild_tree()
        if data:
            self.ui.show_plane("both")
        self.ui.mode(self.ui.canvas.mode)
        self.ui.select(self.ui.canvas.selected)
        self.ui.populate()
        self.title()
        self.busy(bool(self.job))
        self.ui.scale_text()
