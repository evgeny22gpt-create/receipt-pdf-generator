import os
import platform
import tempfile
import time
import unittest
from pathlib import Path
from tkinter import TclError, Tk
from unittest.mock import patch

import receipt_pdf_generator as generator
from receipt_generator_app import GenerateJob, OPEN_MODES, ReceiptGeneratorApp


class ReceiptGeneratorTests(unittest.TestCase):
    def test_render_template_escapes_values_and_supports_raw_triple_braces(self):
        template = "<p>{{name}}</p><section>{{{html}}}</section><span>{amount}</span>"
        rendered = generator.render_template(
            template,
            {"name": "Анна & Олег", "html": "<b>сырой HTML</b>", "amount": "1500"},
            allow_html=False,
        )

        self.assertIn("Анна &amp; Олег", rendered)
        self.assertIn("<b>сырой HTML</b>", rendered)
        self.assertIn("<span>1500</span>", rendered)

    def test_parse_rows_spec_supports_all_single_ranges_and_lists(self):
        self.assertEqual(generator.parse_rows_spec("all", 5), [0, 1, 2, 3, 4])
        self.assertEqual(generator.parse_rows_spec("1,3-4", 5), [0, 2, 3])
        self.assertEqual(generator.parse_rows_spec("4-2", 5), [1, 2, 3])

    def test_css_injection_adds_pdf_table_rules_and_base_url(self):
        html = "<html><head></head><body><table><tr><td>x</td></tr></table></body></html>"
        rendered = generator.inject_head_items(html, Path.cwd(), generator.pdf_css(None))

        self.assertIn('meta charset="utf-8"', rendered)
        self.assertIn("border-collapse: collapse", rendered)
        self.assertIn("overflow-wrap: anywhere", rendered)
        self.assertIn("table-layout: fixed", rendered)

    def test_weasyprint_runtime_preparation_is_idempotent(self):
        generator.prepare_weasyprint_runtime()
        first_count = len(generator._WEASYPRINT_DLL_HANDLES)
        generator.prepare_weasyprint_runtime()
        second_count = len(generator._WEASYPRINT_DLL_HANDLES)

        self.assertEqual(first_count, second_count)
        if platform.system() == "Windows":
            fontconfig_file = os.environ.get("FONTCONFIG_FILE")
            self.assertTrue(fontconfig_file)
            assert fontconfig_file is not None
            self.assertTrue(Path(fontconfig_file).exists())

    def test_generate_job_is_plain_data_snapshot(self):
        row = {"Номер": "1", "Клиент": "Тест"}
        job = GenerateJob(
            csv_path=Path("data.csv"),
            template_path=Path("template.html"),
            output_dir=Path("output"),
            rows=[(1, dict(row))],
            explicit_font=None,
            name_column="Номер",
            allow_html=False,
            html_only=False,
            open_mode="none",
            zip_after=True,
        )
        row["Клиент"] = "Изменено"

        self.assertEqual(job.rows[0][1]["Клиент"], "Тест")

    def test_gui_row_selection_semantics(self):
        try:
            root = Tk()
        except TclError as exc:
            self.skipTest(f"Tk is not available: {exc}")

        root.withdraw()
        try:
            app = ReceiptGeneratorApp(root)
            app.csv_var.set(str(Path("sample_data/receipts_test_batch.csv").resolve()))
            app.load_csv_preview()

            app.row_spec_var.set("all")
            self.assertEqual(app.selected_row_indexes(), [0, 1, 2, 3, 4])

            app.row_spec_var.set("2-3")
            self.assertEqual(app.selected_row_indexes(), [1, 2])

            app.row_spec_var.set("")
            app.tree.selection_set(("0", "2"))
            self.assertEqual(app.selected_row_indexes(), [0, 2])

            app.clear_row_selection()
            self.assertEqual(app.selected_row_indexes(), [])

            with tempfile.TemporaryDirectory() as tmp:
                app.output_var.set(tmp)
                app.row_spec_var.set("1")
                html_preview = app.render_preview_file(as_pdf=False)
                pdf_preview = app.render_preview_file(as_pdf=True)
                self.assertIsNotNone(html_preview)
                self.assertIsNotNone(pdf_preview)
                assert html_preview is not None
                assert pdf_preview is not None
                self.assertTrue(html_preview.exists())
                self.assertEqual(pdf_preview.read_bytes()[:8], b"%PDF-1.7")
        finally:
            root.destroy()

    def test_gui_button_handlers_open_files_and_update_state(self):
        try:
            root = Tk()
        except TclError as exc:
            self.skipTest(f"Tk is not available: {exc}")

        root.withdraw()
        try:
            app = ReceiptGeneratorApp(root)
            project_dir = Path.cwd()
            csv_path = (project_dir / "sample_data" / "receipts_test_batch.csv").resolve()
            template_path = (project_dir / "sample_templates" / "receipt_template.html").resolve()

            def invoke_button(text: str) -> None:
                matches = []

                def walk(widget):
                    for child in widget.winfo_children():
                        try:
                            child_text = child.cget("text")
                        except Exception:
                            child_text = ""
                        if child_text == text:
                            matches.append(child)
                        walk(child)

                walk(root)
                self.assertTrue(matches, text)
                matches[0].invoke()
                root.update()

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                output_dir = tmp_path / "output"
                picked_output = tmp_path / "picked_output"
                fake_font = tmp_path / "Roboto.ttf"
                fake_font.write_bytes(b"fake-font-for-path-selection")
                opened_paths: list[Path] = []

                def remember_opened(path: Path) -> bool:
                    opened_paths.append(Path(path).resolve())
                    return True

                with (
                    patch("receipt_generator_app.open_generated", side_effect=remember_opened),
                    patch("receipt_generator_app.messagebox.showinfo"),
                    patch("receipt_generator_app.messagebox.showwarning"),
                    patch("receipt_generator_app.messagebox.showerror") as showerror,
                ):
                    instruction_path = app.instruction_path()
                    self.assertIsNotNone(instruction_path)
                    invoke_button("Инструкция")
                    self.assertEqual(opened_paths[-1].name, "receipt_generator_instruction.html")

                    with patch("receipt_generator_app.filedialog.askdirectory", return_value=str(picked_output)):
                        app.browse_output()
                    self.assertEqual(Path(app.output_var.get()), picked_output)
                    invoke_button("Открыть output")
                    self.assertTrue(picked_output.exists())
                    self.assertEqual(opened_paths[-1], picked_output.resolve())

                    with patch("receipt_generator_app.filedialog.askopenfilename", return_value=str(fake_font)):
                        app.browse_font()
                    self.assertEqual(Path(app.font_var.get()), fake_font)
                    app.font_var.set("")

                    with patch("receipt_generator_app.filedialog.askopenfilename", return_value=str(csv_path)):
                        invoke_button("Выбрать CSV")
                    self.assertEqual(app.selected_csv_path(), csv_path)
                    self.assertEqual(len(app.rows), 5)

                    with patch("receipt_generator_app.filedialog.askopenfilename", return_value=str(template_path)):
                        invoke_button("Выбрать шаблон")
                    self.assertEqual(app.selected_template_path(), template_path)

                    with patch(
                        "receipt_generator_app.filedialog.askdirectory",
                        return_value=str((project_dir / "examples").resolve()),
                    ):
                        invoke_button("Добавить папку")
                    self.assertIn(str((project_dir / "examples").resolve()), app.roots_var.get())

                    invoke_button("Сканировать")
                    self.assertTrue(app.csv_files)
                    self.assertTrue(app.template_files)

                    invoke_button("Выделить все")
                    self.assertEqual(len(app.tree.selection()), len(app.rows))
                    invoke_button("Снять выделение")
                    self.assertEqual(len(app.tree.selection()), 0)

                    app.output_var.set(str(output_dir))
                    app.csv_var.set(str(csv_path))
                    app.load_csv_preview()
                    app.template_var.set(str(template_path))
                    app.load_template_info()
                    app.row_spec_var.set("1")

                    invoke_button("Предпросмотр HTML")
                    self.assertEqual(opened_paths[-1].suffix, ".html")
                    self.assertTrue(opened_paths[-1].exists())

                    invoke_button("Предпросмотр PDF")
                    self.assertEqual(opened_paths[-1].suffix, ".pdf")
                    self.assertEqual(opened_paths[-1].read_bytes()[:8], b"%PDF-1.7")

                    output_dir.mkdir(parents=True, exist_ok=True)
                    (output_dir / "manual.pdf").write_bytes(b"%PDF-1.7\nmanual")
                    invoke_button("Экспорт ZIP")
                    self.assertTrue(list(output_dir.glob("all_output_pdfs_*.zip")))
                    self.assertEqual(opened_paths[-1], output_dir.resolve())
                    self.assertFalse(showerror.called)
        finally:
            root.destroy()

    def test_gui_layout_keeps_primary_buttons_inside_window(self):
        try:
            root = Tk()
        except TclError as exc:
            self.skipTest(f"Tk is not available: {exc}")

        try:
            app = ReceiptGeneratorApp(root)
            root.geometry("1180x760+40+40")
            root.update()

            def buttons_with_text(widget, text: str):
                matches = []
                for child in widget.winfo_children():
                    try:
                        child_text = child.cget("text")
                    except Exception:
                        child_text = ""
                    if child_text == text:
                        matches.append(child)
                    matches.extend(buttons_with_text(child, text))
                return matches

            right = root.winfo_rootx() + root.winfo_width()
            bottom = root.winfo_rooty() + root.winfo_height()
            for text in (
                "Инструкция",
                "Добавить папку",
                "Сканировать",
                "Выбрать CSV",
                "Выбрать шаблон",
                "Открыть output",
                "Экспорт ZIP",
                "Предпросмотр HTML",
                "Предпросмотр PDF",
                "Сгенерировать HTML и PDF",
            ):
                matches = buttons_with_text(root, text)
                self.assertTrue(matches, text)
                for button in matches:
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(), right, text)
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), bottom, text)
                    self.assertGreaterEqual(button.winfo_rootx(), root.winfo_rootx(), text)
                    self.assertGreaterEqual(button.winfo_rooty(), root.winfo_rooty(), text)
        finally:
            root.destroy()

    def test_html_files_open_through_file_uri_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            html_path = Path(tmp) / "instruction.html"
            html_path.write_text("<html><body>Инструкция</body></html>", encoding="utf-8")

            with (
                patch("receipt_pdf_generator.platform.system", return_value="Windows"),
                patch("receipt_pdf_generator.subprocess.Popen") as popen,
            ):
                self.assertTrue(generator.open_generated(html_path))

            command = popen.call_args.args[0]
            self.assertEqual(command[:4], ["cmd", "/c", "start", ""])
            self.assertEqual(command[4], html_path.resolve().as_uri())

    def test_generate_button_creates_pdf_zip_and_reenables_button(self):
        try:
            root = Tk()
        except TclError as exc:
            self.skipTest(f"Tk is not available: {exc}")

        root.withdraw()
        try:
            app = ReceiptGeneratorApp(root)
            project_dir = Path.cwd()
            none_mode = next(label for label, mode in OPEN_MODES.items() if mode == "none")

            with tempfile.TemporaryDirectory() as tmp:
                output_dir = Path(tmp)
                app.csv_var.set(str((project_dir / "sample_data" / "receipts_test_batch.csv").resolve()))
                app.load_csv_preview()
                app.template_var.set(str((project_dir / "sample_templates" / "receipt_template.html").resolve()))
                app.load_template_info()
                app.output_var.set(str(output_dir))
                app.row_spec_var.set("1")
                app.open_mode_var.set(none_mode)
                app.zip_after_var.set(True)

                with (
                    patch("receipt_generator_app.open_generated"),
                    patch("receipt_generator_app.messagebox.showinfo"),
                    patch("receipt_generator_app.messagebox.showwarning"),
                    patch("receipt_generator_app.messagebox.showerror") as showerror,
                ):
                    app.generate_button.invoke()
                    deadline = time.time() + 20
                    while time.time() < deadline and str(app.generate_button.cget("state")) == "disabled":
                        root.update()
                        time.sleep(0.05)
                    root.update()

                    self.assertEqual(str(app.generate_button.cget("state")), "normal")
                    self.assertTrue(list(output_dir.glob("*.pdf")))
                    self.assertTrue(list(output_dir.glob("*.zip")))
                    self.assertFalse(showerror.called)
        finally:
            root.destroy()

    def test_create_pdf_zip_packs_generated_pdfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first = tmp_path / "first.pdf"
            second = tmp_path / "second.pdf"
            first.write_bytes(b"%PDF-1.7\none")
            second.write_bytes(b"%PDF-1.7\ntwo")

            zip_path = generator.create_pdf_zip([first, second], tmp_path, prefix="receipts")

            self.assertTrue(zip_path.exists())
            self.assertGreater(zip_path.stat().st_size, 100)

    def test_convert_html_to_pdf_creates_valid_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_path = tmp_path / "receipt.pdf"
            html = generator.inject_head_items(
                "<html><body><table><tr><td>Привет PDF</td></tr></table></body></html>",
                tmp_path,
                generator.pdf_css(generator.find_font_file(None, [tmp_path])),
            )

            generator.convert_html_to_pdf(html, pdf_path, tmp_path)

            self.assertTrue(pdf_path.exists())
            self.assertGreater(pdf_path.stat().st_size, 1000)
            self.assertEqual(pdf_path.read_bytes()[:8], b"%PDF-1.7")


if __name__ == "__main__":
    unittest.main()
