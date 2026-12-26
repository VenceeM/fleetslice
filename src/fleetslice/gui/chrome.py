"""The window's actions, menus, toolbars and empty-plate prompt."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from fleetslice.gui.widgets import button


class Chrome:
    """Mixed into the main window."""

    def _action(self, text: str, slot, shortcut: str | QKeySequence.StandardKey = "") -> QAction:
        action = QAction(text, self)
        action.triggered.connect(lambda _=False: slot())
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.addAction(action)
        return action

    def _make_actions(self) -> None:
        key = QKeySequence.StandardKey
        document = self.document
        self.add_action = self._action("Add model…", self.choose_models, key.Open)
        self.new_action = self._action("New plate", self.new_plate, key.New)
        self.open_project_action = self._action(
            "Open project…", self.choose_project, "Ctrl+Shift+O"
        )
        self.save_project_action = self._action("Save project", self.save_project, key.Save)
        self.save_as_action = self._action(
            "Save project as…", lambda: self.save_project(ask=True), "Ctrl+Shift+S"
        )
        self.export_action = self._action("Export G-code…", self.export, "Ctrl+E")
        self.print_action = self._action("Print…", self.print_plate, "Ctrl+P")
        self.engine_action = self._action("Locate Snapmaker Orca…", self.choose_engine)
        self.quit_action = self._action("Quit", self.close, "Ctrl+Q")
        self.undo_action = self._action("Undo", document.undo, key.Undo)
        self.redo_action = self._action("Redo", document.redo, "Ctrl+Shift+Z")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.duplicate_action = self._action("Duplicate", document.duplicate, "Ctrl+D")
        self.delete_action = self._action("Delete", document.delete, key.Delete)
        self.delete_action.setShortcuts([QKeySequence("Del"), QKeySequence("Backspace")])
        self.prepare_action = self._action(
            "Auto prepare: repair, turn and arrange everything", self.auto_prepare, "Shift+A"
        )
        self.auto_action = self._action(
            "Prepare automatically when models are added",
            lambda: self.set_auto_prepare(not self.auto_action.isChecked()),
        )
        self.auto_action.setCheckable(True)
        self.arrange_action = self._action("Arrange", self.arrange, "A")
        self.flat_action = self._action("Lay flat on a face", self.toggle_flat, "F")
        self.flat_action.setCheckable(True)
        self.paint_action = self._action("Paint toolheads", self.toggle_paint, "P")
        self.paint_action.setCheckable(True)
        self.cut_action = self._action("Cut object…", self.cut_object, "C")
        self.settings_action = self._action(
            "Object settings…", self.object_settings, "O"
        )
        self.repair_action = self._action("Repair holes and faults", self.repair_selected, "R")
        self.orient_action = self._action(
            "Auto-orient: best side down", self.auto_orient_selected, "T"
        )
        self.simulate_action = self._action("Simulate printing…", self.open_simulation, "Ctrl+I")
        self.business_action = self._action("Business…", self.open_business, "Ctrl+B")
        self.spools_action = self._action("Filament spools", lambda: self.show_device("Spools"))
        self.statistics_action = self._action(
            "Print statistics", lambda: self.show_device("Statistics")
        )
        self.escape_action = self._action("Cancel / deselect", self.escape, "Esc")
        self.view_action = self._action("Reset view", self.view.reset_camera, "0")
        self.top_action = self._action("Top view", self.view.top_view, "7")
        self.slice_action = self._action("Slice plate", self.slice, "Ctrl+R")
        self.tower_action = self._action("Temperature tower…", self.temperature_tower)
        self.tab_actions = [
            self._action(name, lambda i=index: self.show_tab(i), f"Ctrl+{index + 1}")
            for index, name in enumerate(("Prepare", "Preview", "Device"))
        ]
        self.shortcuts_action = self._action("Keyboard and mouse…", self.show_shortcuts, "F1")
        self.start_action = self._action("Getting started…", self.show_getting_started)
        self.setup_action = self._action("Setup: printer and filament…", self.show_setup)
        self.simple_action = self._action(
            "Simple mode", lambda: self.set_simple(not self.sidebar.panel.simple), "Ctrl+M"
        )
        self.simple_action.setCheckable(True)
        self.light_action = self._action(
            "Light theme",
            lambda: self.set_theme("dark" if self.settings.value("theme") == "light" else "light"),
        )
        self.light_action.setCheckable(True)

    def _menu(self, title: str, actions: list[QAction | None]) -> QWidget:
        widget = button(title, lambda: None, "flat")
        menu = QMenu(widget)
        for action in actions:
            menu.addAction(action) if action else menu.addSeparator()
        widget.setMenu(menu)
        return widget

    def _tool(self, action: QAction, text: str, name: str = "flat") -> QWidget:
        """A button that follows an action's enabled and checked state."""
        widget = button(text, action.trigger, name)
        keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        widget.setToolTip(f"{action.text().rstrip('…')} ({keys})" if keys else action.text())
        widget.setCheckable(action.isCheckable())
        self._tools.append((widget, action, widget.toolTip()))

        def follow() -> None:
            widget.setEnabled(action.isEnabled())
            widget.setChecked(action.isChecked())

        action.changed.connect(follow)
        widget.clicked.connect(lambda _=False: follow())
        follow()
        return widget

    def _top_bar(self) -> QWidget:
        top = QWidget(objectName="topbar")
        top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar = QHBoxLayout(top)
        bar.setContentsMargins(8, 4, 8, 4)
        self._tools = []
        file_menu = self._menu("File ▾", [
            self.new_action, self.add_action, None, self.open_project_action,
            self.save_project_action, self.save_as_action, None, self.export_action,
            self.engine_action, None, self.quit_action,
        ])
        self.recent_menu = QMenu("Open recent", file_menu)
        self.recent_menu.setToolTipsVisible(True)
        file_menu.menu().insertMenu(self.open_project_action, self.recent_menu)
        bar.addWidget(file_menu)
        bar.addWidget(self._menu("View ▾", [
            self.simple_action, self.light_action, self.auto_action, None,
            self.spools_action, self.statistics_action,
        ]))
        bar.addWidget(self._tool(self.business_action, "Business"))
        bar.addWidget(self._tool(self.simulate_action, "Simulate"))
        bar.addWidget(self._menu("Calibration ▾", [self.tower_action]))
        bar.addWidget(self._menu("Help ▾", [
            self.start_action, self.setup_action, self.shortcuts_action,
        ]))
        bar.addWidget(self._tool(self.undo_action, "↶ Undo"))
        bar.addWidget(self._tool(self.redo_action, "↷ Redo"))
        bar.addStretch()
        self.tabs = QButtonGroup(self)
        for index, label in enumerate(("Prepare", "Preview", "Device")):
            tab = button(label, lambda i=index: self.show_tab(i), "tab")
            tab.setCheckable(True)
            self.tabs.addButton(tab, index)
            bar.addWidget(tab)
        bar.addStretch()
        self.slice_button = button("Slice plate", self.slice_or_cancel, "primary", "Ctrl+R")
        self.slice_button.setMinimumWidth(120)
        bar.addWidget(self.slice_button)
        self.print_button = self._tool(self.print_action, "Print…", "")
        bar.addWidget(self.print_button)
        self.export_button = self._tool(self.export_action, "Export G-code", "")
        bar.addWidget(self.export_button)
        return top

    def _view_bar(self) -> QWidget:
        holder = QWidget(objectName="viewbar")
        holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar = QHBoxLayout(holder)
        bar.setContentsMargins(8, 3, 8, 3)
        self.edit_tools = [
            self._tool(self.add_action, "+ Add"),
            self._tool(self.prepare_action, "Auto prepare"),
            self._tool(self.arrange_action, "Arrange"),
            self._tool(self.flat_action, "Lay flat"),
            self._tool(self.paint_action, "Paint"),
            self._tool(self.cut_action, "Cut"),
            self._tool(self.orient_action, "Auto-orient"),
            self._tool(self.repair_action, "Repair"),
            self._tool(self.duplicate_action, "Duplicate"),
            self._tool(self.delete_action, "Delete"),
        ]
        for widget in self.edit_tools:
            bar.addWidget(widget)
        bar.addStretch()
        bar.addWidget(self._tool(self.top_action, "Top"))
        bar.addWidget(self._tool(self.view_action, "Reset view"))
        return holder

    def _plate_bar(self) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(8, 2, 8, 2)
        self.plate_tabs = QTabBar()
        self.plate_tabs.setExpanding(False)
        self.plate_tabs.setDrawBase(False)
        self.plate_tabs.addTab("Plate 1 (0)")
        self.plate_tabs.currentChanged.connect(lambda i: self.document.switch(i))
        row.addWidget(self.plate_tabs)
        row.addWidget(button("+ Add plate", self.add_plate, "flat"))
        self.remove_plate_button = button("Remove plate", self.remove_plate, "flat")
        self.remove_plate_button.setEnabled(False)
        row.addWidget(self.remove_plate_button)
        self.slice_all_button = button("Slice all plates", lambda: self.slice_all(), "flat")
        self.slice_all_button.setVisible(False)
        row.addWidget(self.slice_all_button)
        row.addStretch()
        self.plate_holder = holder
        return holder

    def _workspace(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.sidebar)
        stage = QVBoxLayout()
        stage.setSpacing(0)
        stage.addWidget(self._view_bar())
        stage.addWidget(self._plate_bar())
        stage.addWidget(self.paint_mode)
        stage.addWidget(self.view, 1)
        stage.addWidget(self.notices)
        row.addLayout(stage, 1)
        row.addWidget(self.preview.slider_column)
        row.addWidget(self.preview)

        # Shown over the empty plate.
        self.empty = QFrame(self.view, objectName="empty")
        inner = QVBoxLayout(self.empty)
        inner.setContentsMargins(30, 20, 30, 20)
        title = QLabel("Drop STL, OBJ or 3MF files here")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 17px; font-weight: 600;")
        inner.addWidget(title)
        steps = QLabel("Then check the printer and filament on the left,\n"
                       "press Slice plate, and look at the preview.", objectName="hint")
        steps.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inner.addWidget(steps)
        inner.addWidget(button("Add model…", self.choose_models, "primary"))
        inner.addWidget(button("Open project…", self.choose_project))
        self.empty_recent = QVBoxLayout()
        inner.addLayout(self.empty_recent)
        self.view.installEventFilter(self)
        return page

    def _status_bar(self) -> QHBoxLayout:
        status = QHBoxLayout()
        status.setContentsMargins(10, 3, 10, 5)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        status.addWidget(self.message, 1)
        self._progress_widgets(status)
        self.locate_button = button("Locate Orca…", self.choose_engine)
        status.addWidget(self.locate_button)
        return status

    def eventFilter(self, watched, event) -> bool:
        if watched is self.view and event.type() == event.Type.Resize:
            self._place_empty()
        return super().eventFilter(watched, event)

    def _place_empty(self) -> None:
        self.empty.adjustSize()
        self.empty.move(
            (self.view.width() - self.empty.width()) // 2,
            (self.view.height() - self.empty.height()) // 2,
        )

    def say(self, text: str) -> None:
        self.message.setText(text)
        self.details_button.hide()

    def show_shortcuts(self) -> None:
        rows = "".join(
            f"<tr><td><b>{a.shortcut().toString(QKeySequence.SequenceFormat.NativeText)}</b>"
            f"&nbsp;&nbsp;</td><td>{a.text().rstrip('…')}</td></tr>"
            for a in self.actions() if not a.shortcut().isEmpty()
        )
        QMessageBox.information(
            self, "Keyboard and mouse",
            f"<table>{rows}<tr><td><b>Arrows</b></td><td>Move selection 1 mm "
            "(Shift: 10 mm)</td></tr></table><p>Drag an object to move it. Drag empty space "
            "to turn the view, right-drag to pan, wheel to zoom.</p>"
            "<p>Hold the pointer over any button to see what it does.</p>",
        )
