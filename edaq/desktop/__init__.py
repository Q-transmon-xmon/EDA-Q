"""Native EDA-Q workbench. Importing this package does not import a Qt binding."""


def main(argv=None):
    """Start the desktop editor, optionally opening a v2 project with --profile."""
    import argparse
    from contextlib import nullcontext

    parser = argparse.ArgumentParser(prog="edaq-desktop", description="EDA-Q desktop editor")
    parser.add_argument("project", nargs="?", help="EDA-Q v2 layout project JSON")
    parser.add_argument("--profile", help="active reference or qfoundry profile")
    parser.add_argument(
        "--safe-mode",
        action="store_true",
        help="Start with default appearance, shortcuts and window layout",
    )
    parser.add_argument(
        "--q36", action="store_true", help="Open the bundled Flip-Chip V1 reference study"
    )
    args = parser.parse_args(argv)
    if args.q36 and args.project:
        parser.error("--q36 cannot be combined with a project")
    if args.profile and not args.project:
        parser.error("--profile requires a project")
    from ._journal import Journal

    try:
        journal = Journal()
    except OSError:
        # A full or read-only state volume must not prevent opening and saving a project.
        journal = None
    with journal if journal is not None else nullcontext():
        try:
            from ._window import create

            app, window = create(safe_mode=args.safe_mode)
            if journal:
                journal.attach(window)
            else:
                from PySide6.QtWidgets import QMessageBox

                from ._i18n import tr

                QMessageBox.warning(
                    window,
                    tr("运行错误"),
                    tr(
                        "无法写入本地日志，运行错误将仅输出到终端。请检查用户目录的权限和可用空间。"
                    ),
                )
            if not args.safe_mode and window.preferences.workspace.restore():
                window.show()
            else:
                window.showMaximized()
            if args.q36:
                window.open_reference_study()
            elif args.project:
                window.open_path(args.project, args.profile)
            else:
                window.editor.recovery.prompt(window.editor, startup=True)
            return app.exec()
        except Exception as exc:
            if journal:
                journal.startup_failure(exc)
            else:
                import sys

                sys.__excepthook__(type(exc), exc, exc.__traceback__)
            return 2
