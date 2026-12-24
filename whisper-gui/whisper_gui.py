"""Whisper GUI — современный интерфейс транскрибации."""
import os
import sys
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import ttkbootstrap as ttk
from ttkbootstrap.constants import *

from transcriber import (
    VALID_MODELS,
    load_model,
    validate_url,
    validate_file,
    format_time,
    transcribe_file,
    download_audio,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEBUG_LOG = os.path.join(SCRIPT_DIR, "debug.log")


def _debug(msg):
    import datetime
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    with open(DEBUG_LOG, "a", encoding="utf-8") as f:
        f.write(f"[{ts}] {msg}\n")


# --- Константы ---

MODEL_OPTIONS = ["tiny", "base", "small", "medium", "large"]
MODEL_RAM = {"tiny": 1, "base": 1, "small": 2, "medium": 5, "large": 10}
MODEL_INFO = {
    "tiny":   "очень быстро, меньшее качество",
    "base":   "быстро, хорошее качество (рекомендуется)",
    "small":  "средне, отличное качество",
    "medium": "медленно, превосходное качество",
    "large":  "очень медленно, максимальное качество",
}
LANGUAGE_OPTIONS = {
    "Русский": "ru", "English": "en", "Deutsch": "de",
    "Français": "fr", "Español": "es", "Italiano": "it",
    "中文": "zh", "日本語": "ja", "Português": "pt", "العربية": "ar",
}
OUTPUT_FORMATS = ["txt", "srt", "vtt", "docx"]


def _get_system_ram_gb():
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if 'MemTotal' in line:
                    return int(line.split()[1]) / 1024 / 1024
    except:
        pass
    try:
        import psutil
        return psutil.virtual_memory().total / (1024**3)
    except:
        pass
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        c_ulonglong = ctypes.c_ulonglong
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", c_ulonglong), ("ullAvailPhys", c_ulonglong),
                ("ullTotalPageFile", c_ulonglong), ("ullAvailPageFile", c_ulonglong),
                ("ullTotalVirtual", c_ulonglong), ("ullAvailVirtual", c_ulonglong),
                ("ullAvailExtendedVirtual", c_ulonglong),
            ]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullTotalPhys / (1024**3)
    except:
        return 8


def _model_label(name: str) -> str:
    ram = MODEL_RAM.get(name, 0)
    desc = MODEL_INFO.get(name, "")
    return f"{name}  ({ram} GB RAM) — {desc}"


def friendly_error(exc: Exception) -> str:
    msg = str(exc).strip()
    lower = msg.lower()
    if "timeout" in lower or "timed out" in lower:
        return "Сервер не отвечает (тайм-аут).\nПроверьте интернет.\nЕсли VPN — выключите."
    if "connection refused" in lower:
        return "Сервер отклонил подключение.\nВозможно, сайт заблокирован."
    if "connectionreset" in lower or "connection reset" in lower:
        return "Соединение разорвалось. Проверьте интернет."
    if "name resolution" in lower or "name or service not known" in lower:
        return "Не удаётся найти сервер. Проверьте подключение."
    if "unable to download webpage" in lower:
        return "Не удалось загрузить страницу.\n— Видео удалено\n— Сайт заблокирован (выключите VPN)\n— Нет интернета"
    if "no video found" in lower or "no formats found" in lower:
        return "Видео не найдено."
    if "ffmpeg" in lower:
        return "Не найден ffmpeg.\nСкачайте: https://ffmpeg.org/download.html"
    if "out of memory" in lower or "oom" in lower:
        return "Мало оперативной памяти.\nВыберите модель поменьше."
    short = msg[:200] + "..." if len(msg) > 200 else msg
    return f"Ошибка:\n{short}"


def _format_srt_time(seconds: float) -> str:
    h = int(seconds // 3600); m = int((seconds % 3600) // 60)
    s = int(seconds % 60); ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _format_vtt_time(seconds: float) -> str:
    h = int(seconds // 3600); m = int((seconds % 3600) // 60)
    s = int(seconds % 60); ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def segments_to_txt(segments):
    return "\n".join(text for _, _, text in segments)


def segments_to_srt(segments):
    lines = []
    for i, (start, end, text) in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(f"{_format_srt_time(start)} --> {_format_srt_time(end)}")
        lines.append(text); lines.append("")
    return "\n".join(lines)


def segments_to_vtt(segments):
    lines = ["WEBVTT", ""]
    for i, (start, end, text) in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(f"{_format_vtt_time(start)} --> {_format_vtt_time(end)}")
        lines.append(text); lines.append("")
    return "\n".join(lines)


def segments_to_docx(segments, output_path, timestamps=False):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles['Normal'].font.size = Pt(12)
    doc.add_heading('Транскрипция', level=1)
    for start, end, text in segments:
        if timestamps:
            p = doc.add_paragraph()
            run = p.add_run(f"[{format_time(start)} → {format_time(end)}] ")
            run.bold = True
            p.add_run(text)
        else:
            doc.add_paragraph(text)
    doc.save(output_path)


def diarize_with_pyannote(audio_path, num_speakers=None):
    from pyannote.audio import Pipeline
    import torch
    pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-3.1",
        token=os.environ.get("HF_TOKEN", None)
    )
    if torch.cuda.is_available():
        pipeline.to(torch.device("cuda"))
    diarization = pipeline(audio_path, num_speakers=num_speakers)
    return [(turn.start, turn.end, speaker) for turn, _, speaker in diarization.itertracks(yield_label=True)]


# --- GUI ---

class WhisperApp:
    def __init__(self):
        self.root = ttk.Window(title="Whisper GUI — Транскрибация",
                               themename="cosmo", size=(800, 780), minsize=(680, 640))
        self.input_mode_var = tk.StringVar(value="file")
        self.file_path_var = tk.StringVar()
        self.url_var = tk.StringVar()
        self.model_var = tk.StringVar(value="base")
        self.language_var = tk.StringVar(value="Русский")
        self.output_txt_var = tk.BooleanVar(value=False)
        self.output_srt_var = tk.BooleanVar(value=False)
        self.output_vtt_var = tk.BooleanVar(value=False)
        self.output_docx_var = tk.BooleanVar(value=True)
        self.timestamps_var = tk.BooleanVar(value=False)
        self.diarize_var = tk.BooleanVar(value=False)
        self.is_transcribing = False
        self._segments = []
        self._mode = "file"
        self._msg_queue = queue.Queue()

        self._build_ui()
        self._poll_queue()  # запускаем опрос очереди

    def _poll_queue(self):
        """Опрос очереди сообщений из фонового потока."""
        try:
            while True:
                msg_type, *args = self._msg_queue.get_nowait()
                if msg_type == "progress":
                    self.progress.config(value=max(0, min(100, args[0])))
                    if len(args) > 1 and args[1]:
                        self.status_label.config(text=args[1])
                elif msg_type == "log":
                    self._log_to_text(args[0])
                elif msg_type == "error":
                    self.progress.config(value=0)
                    self.status_label.config(text="Ошибка")
                    messagebox.showerror("Ошибка", args[0])
                elif msg_type == "done":
                    self.is_transcribing = False
                    self.transcribe_btn.config(state="normal")
                    if self._segments:
                        self.save_btn.config(state="normal")
        except queue.Empty:
            pass
        self.root.after(50, self._poll_queue)

    def _log_to_text(self, msg: str):
        """Вставить текст в output_text + записать в debug.log."""
        _debug(f"[OUTPUT] {msg[:200]}")
        self.output_text.insert(END, msg + "\n")
        self.output_text.see(END)

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=15)
        main.pack(fill=BOTH, expand=True)
        sys_ram = _get_system_ram_gb()
        ttk.Label(main, text="Whisper GUI", font=("Segoe UI", 18, "bold")).pack(anchor=W)
        ttk.Label(main, text=f"Транскрибация аудио и видео  |  Ваша RAM: {sys_ram:.1f} GB",
                  bootstyle="secondary").pack(anchor=W, pady=(0, 12))

        # Источник
        src = ttk.LabelFrame(main, text="  Источник  ", padding=10, bootstyle="info")
        src.pack(fill=X, pady=(0, 10))
        rf = ttk.Frame(src); rf.pack(fill=X)
        ttk.Radiobutton(rf, text="  Файл на компьютере", variable=self.input_mode_var,
                        value="file", command=self._toggle_input_mode,
                        bootstyle="info-toolbutton").pack(side=LEFT)
        ttk.Radiobutton(rf, text="  Ссылка (YouTube, Vimeo, NTV.ru...)", variable=self.input_mode_var,
                        value="url", command=self._toggle_input_mode,
                        bootstyle="info-toolbutton").pack(side=LEFT, padx=(10, 0))

        self.file_frame = ttk.Frame(src)
        self.file_frame.pack(fill=X, pady=(8, 0))
        self.file_entry = ttk.Entry(self.file_frame, textvariable=self.file_path_var)
        self.file_entry.pack(side=LEFT, fill=X, expand=True, padx=(0, 8))
        self.browse_btn = ttk.Button(self.file_frame, text="Обзор", command=self._browse_file,
                                     bootstyle="outline", width=10)
        self.browse_btn.pack(side=LEFT)

        self.url_frame = ttk.Frame(src)
        self.url_entry = tk.Entry(self.url_frame, textvariable=self.url_var,
                                  font=("Segoe UI", 10), relief="solid", bd=1)
        self.url_entry.pack(side=LEFT, fill=X, expand=True)

        # Ctrl+V — перехват только Ctrl+V, всё остальное (Ctrl+C, Ctrl+A...) работает как обычно
        def _on_keypress(event):
            ctrl = (event.state & 4) != 0 or (event.state & 8) != 0
            if ctrl and event.keycode == 86:  # Ctrl+V
                try:
                    text = self.root.clipboard_get()
                    self.url_entry.delete(0, END)
                    self.url_entry.insert(0, text)
                except tk.TclError:
                    pass
                return "break"
            # Все остальные клавиши — не трогаем, пусть Entry обрабатывает сам

        self.url_entry.bind("<KeyPress>", _on_keypress)
        self.url_frame.pack_forget()

        # Настройки
        stg = ttk.LabelFrame(main, text="  Настройки  ", padding=10, bootstyle="info")
        stg.pack(fill=X, pady=(0, 10))

        r1 = ttk.Frame(stg); r1.pack(fill=X, pady=(0, 6))
        ttk.Label(r1, text="Модель:", width=10).pack(side=LEFT)
        self.model_combo = ttk.Combobox(r1, textvariable=self.model_var,
                                        values=[_model_label(m) for m in MODEL_OPTIONS],
                                        state="readonly", width=55)
        self.model_combo.pack(side=LEFT, padx=(0, 10))
        self.model_combo.current(1)

        r2 = ttk.Frame(stg); r2.pack(fill=X, pady=(0, 6))
        ttk.Label(r2, text="Язык:", width=10).pack(side=LEFT)
        ttk.Combobox(r2, textvariable=self.language_var,
                     values=list(LANGUAGE_OPTIONS.keys()), state="readonly", width=14).pack(side=LEFT)

        r3 = ttk.Frame(stg); r3.pack(fill=X)
        ttk.Label(r3, text="Формат:", width=10).pack(side=LEFT)
        ttk.Checkbutton(r3, text=".docx", variable=self.output_docx_var, bootstyle="info").pack(side=LEFT, padx=(5, 0))
        ttk.Checkbutton(r3, text=".txt", variable=self.output_txt_var, bootstyle="info").pack(side=LEFT, padx=(10, 0))
        ttk.Checkbutton(r3, text=".srt", variable=self.output_srt_var, bootstyle="info").pack(side=LEFT, padx=(10, 0))
        ttk.Checkbutton(r3, text=".vtt", variable=self.output_vtt_var, bootstyle="info").pack(side=LEFT, padx=(10, 0))
        ttk.Checkbutton(r3, text="  с таймкодами", variable=self.timestamps_var, bootstyle="secondary").pack(side=LEFT, padx=(20, 0))

        # TODO(v2): скрыто до решения проблемы с HF-токеном pyannote
        # r4 = ttk.Frame(stg); r4.pack(fill=X, pady=(6, 0))
        # ttk.Label(r4, text="Дополнительно:", width=10).pack(side=LEFT)
        # ttk.Checkbutton(r4, text="  Определение спикеров (pyannote)",
        #                 variable=self.diarize_var, bootstyle="warning").pack(side=LEFT)

        # Кнопки
        bf = ttk.Frame(main); bf.pack(fill=X, pady=(0, 10))
        self.transcribe_btn = ttk.Button(bf, text="  Транскрибировать  ",
                                         command=self._start_transcription,
                                         bootstyle="success", width=20)
        self.transcribe_btn.pack(side=LEFT)
        self.save_btn = ttk.Button(bf, text="  Сохранить результат  ",
                                   command=self._save_result, bootstyle="outline",
                                   width=20, state="disabled")
        self.save_btn.pack(side=LEFT, padx=(10, 0))

        # Прогресс
        pf = ttk.Frame(main); pf.pack(fill=X, pady=(0, 10))
        self.progress = ttk.Progressbar(pf, bootstyle="success-striped", maximum=100, value=0)
        self.progress.pack(fill=X)
        self.status_label = ttk.Label(pf, text="Готово", bootstyle="secondary")
        self.status_label.pack(anchor=W, pady=(4, 0))

        # Вывод
        of = ttk.LabelFrame(main, text="  Результат  ", padding=10, bootstyle="info")
        of.pack(fill=BOTH, expand=True)
        self.output_text = tk.Text(of, height=10, wrap=WORD, font=("Consolas", 10),
                                   bg="#f8f9fa", fg="#212529",
                                   insertbackground="#212529", selectbackground="#0d6efd")

        # Запрещаем редактирование, но разрешаем копирование и выделение
        def _block_edit(event):
            # Разрешаем: Ctrl+C, Ctrl+A, Ctrl+Ins, стрелки, PgUp/PgDn, Home/End
            ctrl = (event.state & 4) != 0
            allowed_keys = {
                'c', 'a', 'Insert', 'Up', 'Down', 'Left', 'Right',
                'Home', 'End', 'Prior', 'Next', 'Tab',
            }
            if ctrl and event.keysym.lower() in ('c', 'a', 'insert'):
                return  # allow copy/select-all
            if event.keysym in allowed_keys:
                return  # allow navigation
            if event.state & 4:  # other Ctrl combos — allow (don't block)
                return
            return "break"  # block typing, Delete, Backspace etc.

        self.output_text.bind("<Key>", _block_edit)
        sb = ttk.Scrollbar(of, command=self.output_text.yview)
        self.output_text.configure(yscrollcommand=sb.set)
        sb.pack(side=RIGHT, fill=Y)
        self.output_text.pack(fill=BOTH, expand=True)

    def _toggle_input_mode(self):
        mode = self.input_mode_var.get()
        if mode == self._mode:
            return
        self._mode = mode
        if mode == "file":
            self.url_frame.pack_forget()
            self.file_frame.pack(fill=X, pady=(8, 0))
        else:
            self.file_frame.pack_forget()
            self.url_frame.pack(fill=X, pady=(8, 0))
            self.root.after(100, lambda: self.url_entry.focus_set())

    def _browse_file(self):
        path = filedialog.askopenfilename(filetypes=[
            ("Аудио и видео", "*.mp3 *.wav *.m4a *.flac *.ogg *.wma *.mp4 *.avi *.mkv *.mov *.webm"),
            ("Все файлы", "*.*")])
        if path:
            self.file_path_var.set(path)

    def _start_transcription(self):
        if self.is_transcribing:
            return
        mode = self.input_mode_var.get()
        if mode == "file":
            path = self.file_path_var.get()
            if not validate_file(path):
                messagebox.showerror("Ошибка", "Выберите аудио- или видеофайл.")
                return
            source = path
        else:
            url = self.url_var.get().strip()
            if not validate_url(url):
                messagebox.showerror("Ошибка", "Введите ссылку (https://...)")
                return
            source = url

        model_name = self._get_selected_model()
        language = LANGUAGE_OPTIONS.get(self.language_var.get(), "ru")

        if not any([self.output_txt_var.get(), self.output_srt_var.get(),
                    self.output_vtt_var.get(), self.output_docx_var.get()]):
            messagebox.showerror("Ошибка", "Выберите хотя бы один формат.")
            return

        if self.diarize_var.get():
            try:
                from pyannote.audio import Pipeline
            except ImportError:
                messagebox.showerror("pyannote не установлен",
                    "Установите вручную:\npip install pyannote.audio")
                return

        self.output_text.delete("1.0", END)
        self._segments = []
        self.progress.config(value=0)
        self.is_transcribing = True
        self.transcribe_btn.config(state="disabled")
        self.save_btn.config(state="disabled")

        _debug(f"Starting transcription: mode={mode} model={model_name} lang={language}")
        threading.Thread(target=self._worker, args=(source, mode, model_name, language), daemon=True).start()

    def _worker(self, source, mode, model_name, language):
        """Фоновый поток — вся тяжёлая работа здесь. GUI обновляется через очередь."""
        q = self._msg_queue
        try:
            q.put(("progress", 5, f"Загрузка модели {model_name}..."))
            q.put(("log", f"Загрузка модели: {model_name}"))
            _debug("Loading model...")
            model = load_model(model_name)
            _debug("Model loaded")
            q.put(("progress", 15, "Модель загружена"))

            file_path = source
            if mode == "url":
                q.put(("log", "Скачивание аудио по ссылке..."))
                _debug("Downloading audio...")

                def _on_dl_progress(percent, status):
                    if percent >= 0:
                        q.put(("progress", 15 + percent * 0.35, status))
                    else:
                        q.put(("progress", -1, status))

                file_path = download_audio(source, SCRIPT_DIR, progress_callback=_on_dl_progress)
                q.put(("progress", 50, "Аудио скачано"))
                q.put(("log", f"Скачано: {os.path.basename(file_path)}"))
                _debug(f"Downloaded: {file_path}")

            q.put(("progress", 55, "Транскрибация..."))
            q.put(("log", "Транскрибация..."))
            _debug("Transcribing...")
            segments = list(transcribe_file(model, file_path, language))
            self._segments = segments
            _debug(f"Transcribed: {len(segments)} segments")
            q.put(("progress", 85, f"Транскрибация завершена: {len(segments)} сегментов"))

            if self.diarize_var.get():
                q.put(("progress", 87, "Определение спикеров..."))
                q.put(("log", "Определение спикеров..."))
                try:
                    diar = diarize_with_pyannote(file_path)
                    merged = []
                    for s_start, s_end, s_text in segments:
                        speaker = "SPEAKER"
                        for d_start, d_end, d_spk in diar:
                            if d_start <= s_start and d_end >= s_end:
                                speaker = d_spk; break
                            elif d_start <= s_start < d_end or d_start < s_end <= d_end:
                                speaker = d_spk; break
                        merged.append((s_start, s_end, f"[{speaker}] {s_text}"))
                    self._segments = merged
                    q.put(("log", f"Найдено спикеров: {len(set(s for _, _, s in diar))}"))
                except Exception as e:
                    q.put(("log", f"Предупреждение: диаризация не удалась — {e}"))

            q.put(("progress", 100, f"Готово — {len(self._segments)} сегментов"))

            parts = []
            if self.output_txt_var.get():
                parts += ["=== TXT ===", segments_to_txt(self._segments), ""]
            if self.output_srt_var.get():
                parts += ["=== SRT ===", segments_to_srt(self._segments), ""]
            if self.output_vtt_var.get():
                parts += ["=== VTT ===", segments_to_vtt(self._segments), ""]
            result = "\n".join(parts) or segments_to_txt(self._segments)
            q.put(("log", result))
            q.put(("log", f"Готово! {len(self._segments)} сегментов."))

        except Exception as e:
            msg = friendly_error(e)
            _debug(f"ERROR: {msg}")
            q.put(("log", f"\nОШИБКА: {msg}"))
            q.put(("error", msg))
        finally:
            q.put(("done",))

    def _get_selected_model(self) -> str:
        label = self.model_var.get()
        for name in MODEL_OPTIONS:
            if label.startswith(name):
                return name
        return "base"

    def _save_result(self):
        if not self._segments:
            return
        formats = []
        if self.output_docx_var.get(): formats.append(("Word документ", "*.docx"))
        if self.output_txt_var.get(): formats.append(("Текстовый файл", "*.txt"))
        if self.output_srt_var.get(): formats.append(("SRT субтитры", "*.srt"))
        if self.output_vtt_var.get(): formats.append(("VTT субтитры", "*.vtt"))
        if not formats: formats = [("Все файлы", "*.*")]
        path = filedialog.asksaveasfilename(defaultextension=".docx",
            filetypes=formats, initialfile="транскрипция")
        if not path: return
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == ".docx": segments_to_docx(self._segments, path, self.timestamps_var.get())
            elif ext == ".srt":
                with open(path, "w", encoding="utf-8") as f: f.write(segments_to_srt(self._segments))
            elif ext == ".vtt":
                with open(path, "w", encoding="utf-8") as f: f.write(segments_to_vtt(self._segments))
            else:
                with open(path, "w", encoding="utf-8") as f: f.write(segments_to_txt(self._segments))
            self._log_to_text(f"Сохранено: {path}")
            messagebox.showinfo("Сохранено", f"Результат сохранён:\n{path}")
        except Exception as e:
            messagebox.showerror("Ошибка", friendly_error(e))

    def run(self):
        self.root.mainloop()


def main():
    WhisperApp().run()

if __name__ == "__main__":
    main()
