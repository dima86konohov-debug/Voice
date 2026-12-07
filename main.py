import os
import io
import re
import json
import time
import wave
import shutil
import zipfile
import threading
import asyncio
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

try:
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
except ImportError:
    pass

from kivy.app import App
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.textinput import TextInput
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.spinner import Spinner, SpinnerOption
from kivy.uix.slider import Slider
from kivy.uix.progressbar import ProgressBar
from kivy.uix.popup import Popup
from kivy.uix.filechooser import FileChooserListView
from kivy.clock import Clock
from kivy.core.audio import SoundLoader
from kivy.utils import platform

Window.clearcolor = (0.09, 0.11, 0.15, 1)
Window.softinput_mode = 'below_target'

EDGE_IMPORT_ERR = ""
try:
    import edge_tts
    HAS_EDGE = True
except Exception as e:
    HAS_EDGE = False
    EDGE_IMPORT_ERR = str(e)

if platform == 'android':
    from jnius import autoclass, PythonJavaClass, java_method, cast
    from android import activity
    from android.permissions import request_permissions, Permission
    from android.runnable import run_on_ui_thread

    PythonActivity = autoclass('org.kivy.android.PythonActivity')
    TextToSpeech = autoclass('android.speech.tts.TextToSpeech')
    Locale = autoclass('java.util.Locale')
    Intent = autoclass('android.content.Intent')
    RecognizerIntent = autoclass('android.speech.RecognizerIntent')
    File = autoclass('java.io.File')
    Uri = autoclass('android.net.Uri')
    Environment = autoclass('android.os.Environment')
    ContentValues = autoclass('android.content.ContentValues')
    BuildVersion = autoclass('android.os.Build$VERSION')
    Bundle = autoclass('android.os.Bundle')
    MediaPlayer = autoclass('android.media.MediaPlayer')
    JavaString = autoclass('java.lang.String')
    HashMap = autoclass('java.util.HashMap')
    LayoutParams = autoclass('android.view.WindowManager$LayoutParams')

    @run_on_ui_thread
    def _apply_keep_screen_on(activity_obj, enable: bool):
        try:
            win = activity_obj.getWindow()
            if enable:
                win.addFlags(LayoutParams.FLAG_KEEP_SCREEN_ON)
            else:
                win.clearFlags(LayoutParams.FLAG_KEEP_SCREEN_ON)
        except Exception:
            pass

    class TTSListener(PythonJavaClass):
        __javainterfaces__ = ['android/speech/tts/TextToSpeech$OnInitListener']
        __javacontext__ = 'app'

        def __init__(self, callback):
            super().__init__()
            self.callback = callback

        @java_method('(I)V')
        def onInit(self, status):
            self.callback(status)


class _SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip_depth = 0
        self._block_tags = {
            "p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote"
        }

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "head", "title"):
            self._skip_depth += 1
        elif t in self._block_tags:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style", "head", "title") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in self._block_tags:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth == 0 and data:
            self.parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r'[ \t\r\f\v]+', ' ', raw)
        raw = re.sub(r' *\n *', '\n', raw)
        raw = re.sub(r'\n{3,}', '\n\n', raw)
        return raw.strip()


class VoiceSpinnerOption(SpinnerOption):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.height = dp(46)
        self.font_size = sp(13.5)
        self.background_normal = ''
        self.background_down = ''
        self.background_color = (0.16, 0.20, 0.27, 1)
        self.color = (0.94, 0.96, 1, 1)
        self.halign = 'left'
        self.valign = 'middle'
        self.shorten = True
        self.shorten_from = 'right'
        self.padding = (dp(12), 0)
        self.bind(size=self._sync_size)

    def _sync_size(self, instance, value):
        instance.text_size = (max(1, value[0] - dp(24)), value[1])


def make_flat_button(text: str, bg_color: tuple, size_hint_x: float = 1.0, font_sp: float = 14) -> Button:
    return Button(
        text=text,
        size_hint_x=size_hint_x,
        background_normal='',
        background_down='',
        background_color=bg_color,
        color=(1, 1, 1, 1),
        font_size=sp(font_sp),
        bold=True,
    )


def make_spinner(text: str, values=(), size_hint_x: float = 1.0, font_sp: float = 13.5) -> Spinner:
    spn = Spinner(
        text=text,
        values=values,
        size_hint_x=size_hint_x,
        background_normal='',
        background_down='',
        background_color=(0.18, 0.22, 0.30, 1),
        color=(0.95, 0.97, 1, 1),
        font_size=sp(font_sp),
        option_cls=VoiceSpinnerOption,
        shorten=True,
        shorten_from='right',
    )
    spn.bind(size=lambda inst, val: setattr(inst, 'text_size', (max(1, val[0] - dp(16)), val[1])))
    spn.halign = 'center'
    spn.valign = 'middle'
    return spn


def format_edge_rate(speed_val: float) -> str:
    pct = int(round((speed_val - 1.0) * 100))
    return f"{pct:+d}%"


def format_edge_pitch(pitch_val: float) -> str:
    hz = int(round((pitch_val - 1.0) * 50))
    return f"{hz:+d}Hz"


def make_safe_filename(text: str, ext: str) -> str:
    cleaned = re.sub(r'[^\w\s-]', '', text, flags=re.UNICODE).strip()
    cleaned = re.sub(r'[-\s]+', '_', cleaned)[:28] or "voice_studio"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return f"{cleaned}_{stamp}.{ext}"


def decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1251", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def clean_text_for_tts(text: str) -> str:
    """Убирает ссылки, HTML-теги, @упоминания, спецсимволы разметки и лишние пробелы."""
    text = re.sub(r'https?://\S+|www\.\S+', '', text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'@[A-Za-z0-9_]+', '', text)
    text = re.sub(r'[#*`~_]+', '', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _parse_fb2_bytes(raw: bytes) -> str:
    m = re.search(br'encoding=["\']([^"\']+)["\']', raw[:250], flags=re.IGNORECASE)
    if m:
        enc = m.group(1).decode("ascii", errors="ignore")
        try:
            xml_str = raw.decode(enc)
        except Exception:
            xml_str = decode_text_bytes(raw)
    else:
        xml_str = decode_text_bytes(raw)

    try:
        root = ET.fromstring(xml_str)
        blocks: list[str] = []
        for body in root.iter():
            if body.tag.split('}')[-1] == 'body':
                for elem in body.iter():
                    tag = elem.tag.split('}')[-1]
                    if tag in ('p', 'v', 'subtitle'):
                        txt = "".join(elem.itertext()).strip()
                        if txt:
                            blocks.append(txt)
                    elif tag == 'empty-line':
                        blocks.append("")
                if blocks:
                    break
        if blocks:
            res = "\n\n".join(b for b in blocks if b)
            return res.strip()
    except Exception:
        pass

    no_bin = re.sub(r'<binary\b[^>]*>.*?</binary>', '', xml_str, flags=re.DOTALL | re.IGNORECASE)
    extractor = _SimpleHTMLTextExtractor()
    extractor.feed(no_bin)
    return extractor.get_text()


def _parse_epub_bytes(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw), 'r') as zf:
        names = zf.namelist()
        name_map = {n.lower(): n for n in names}
        ordered_paths: list[str] = []

        if 'meta-inf/container.xml' in name_map:
            try:
                cont_xml = zf.read(name_map['meta-inf/container.xml'])
                cont_root = ET.fromstring(cont_xml)
                opf_path = ""
                for el in cont_root.iter():
                    if el.tag.split('}')[-1] == 'rootfile':
                        opf_path = el.attrib.get('full-path', '')
                        if opf_path:
                            break
                if opf_path and opf_path in names:
                    opf_dir = os.path.dirname(opf_path)
                    opf_root = ET.fromstring(zf.read(opf_path))
                    manifest = {}
                    spine_ids = []
                    for el in opf_root.iter():
                        t = el.tag.split('}')[-1]
                        if t == 'item':
                            iid = el.attrib.get('id', '')
                            href = el.attrib.get('href', '')
                            if iid and href:
                                full = f"{opf_dir}/{href}".lstrip('/') if opf_dir else href
                                manifest[iid] = full
                        elif t == 'itemref':
                            idref = el.attrib.get('idref', '')
                            if idref:
                                spine_ids.append(idref)
                    for sid in spine_ids:
                        p = manifest.get(sid)
                        if p and p in names:
                            ordered_paths.append(p)
            except Exception:
                ordered_paths = []

        if not ordered_paths:
            ordered_paths = sorted(
                n for n in names if n.lower().endswith(('.xhtml', '.html', '.htm'))
            )

        texts: list[str] = []
        for p in ordered_paths:
            try:
                html_str = decode_text_bytes(zf.read(p))
                ext = _SimpleHTMLTextExtractor()
                ext.feed(html_str)
                part = ext.get_text()
                if part:
                    texts.append(part)
            except Exception:
                continue
        return "\n\n".join(texts).strip()


def parse_book_bytes(raw: bytes, source_name: str) -> str:
    lower = source_name.lower()
    if raw[:4] == b'PK\x03\x04' or lower.endswith('.epub'):
        text = _parse_epub_bytes(raw)
        if text:
            return text
    if lower.endswith('.fb2') or b'<FictionBook' in raw[:4096] or b'<fictionbook' in raw[:4096].lower():
        text = _parse_fb2_bytes(raw)
        if text:
            return text
    return decode_text_bytes(raw)


def estimate_duration_str(char_count: int, speed: float) -> str:
    if char_count <= 0:
        return ""
    secs = int(round(char_count / (15.0 * max(0.5, speed))))
    if secs < 60:
        return f"(~{max(1, secs)} с)"
    mins = secs // 60
    if mins < 60:
        return f"(~{mins} мин)"
    hrs = mins // 60
    rem_m = mins % 60
    return f"(~{hrs}ч {rem_m}м)"


def split_text_for_tts(text: str, max_chars: int = 2000) -> list[str]:
    """Делит текст любой длины на фрагменты по абзацам, предложениям и словам."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    paragraphs = [p.strip() for p in re.split(r'\n\s*\n+', text) if p.strip()]
    units: list[str] = []

    for p in paragraphs:
        if len(p) <= max_chars:
            units.append(p)
        else:
            sentences = re.split(r'(?<=[.!?…])\s+', p)
            for s in sentences:
                s = s.strip()
                if not s:
                    continue
                if len(s) <= max_chars:
                    units.append(s)
                else:
                    words = s.split()
                    buf = ""
                    for w in words:
                        if len(w) > max_chars:
                            if buf:
                                units.append(buf)
                                buf = ""
                            for i in range(0, len(w), max_chars):
                                units.append(w[i:i + max_chars])
                        else:
                            candidate = f"{buf} {w}".strip() if buf else w
                            if len(candidate) <= max_chars:
                                buf = candidate
                            else:
                                if buf:
                                    units.append(buf)
                                buf = w
                    if buf:
                        units.append(buf)

    chunks: list[str] = []
    current = ""
    for u in units:
        if not current:
            current = u
        elif len(current) + 1 + len(u) <= max_chars:
            current = f"{current} {u}"
        else:
            chunks.append(current)
            current = u
    if current:
        chunks.append(current)

    return chunks


def concat_mp3_files(part_paths: list[str], out_path: str):
    with open(out_path, "wb") as fout:
        for p in part_paths:
            with open(p, "rb") as fin:
                shutil.copyfileobj(fin, fout, length=65536)


def concat_wav_files(part_paths: list[str], out_path: str):
    if not part_paths:
        raise ValueError("Нет WAV-файлов для объединения")
    if len(part_paths) == 1:
        shutil.copyfile(part_paths[0], out_path)
        return

    with wave.open(part_paths[0], "rb") as first:
        params = first.getparams()
        frames = [first.readframes(first.getnframes())]

    for p in part_paths[1:]:
        with wave.open(p, "rb") as w:
            if w.getparams()[:3] == params[:3]:
                frames.append(w.readframes(w.getnframes()))
            else:
                shutil.copyfile(part_paths[0], out_path)
                return

    with wave.open(out_path, "wb") as out:
        out.setparams(params)
        for data in frames:
            out.writeframes(data)


class VoiceStudioApp(App):
    def build(self):
        self.all_voices = []
        self.filtered_voices = []
        self.favorite_ids: set[str] = set()
        self.saved_voice_id = ""
        self._restored_voice = False
        self._loading_config = True

        self.tts = None
        self.tts_ready = False
        self.current_sound = None
        self.edge_note = ""
        self.cancel_event = threading.Event()
        self.job_lock = threading.Lock()
        self.is_running = False
        self.is_paused = False
        self.sleep_event = None

        self.last_saved_android_uri = None
        self.last_saved_local_path = None
        self.last_saved_mime = "audio/mpeg"

        self.REQ_CODE_SPEECH = 1001
        self.REQ_CODE_OPEN_BOOK = 1002

        cfg = self._load_config()
        self.favorite_ids = set(cfg.get("favorites", []))
        self.saved_voice_id = cfg.get("voice_id", "")

        root = BoxLayout(
            orientation='vertical',
            padding=[dp(12), dp(12), dp(12), dp(16)],
            spacing=dp(6),
        )

        # Статус и счётчик символов/времени
        top_info = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(6))
        self.status_lbl = Label(
            text="Загрузка голосов...",
            halign='left',
            valign='middle',
            font_size=sp(11.5),
            color=(0.78, 0.84, 0.93, 1),
            size_hint_x=0.66,
        )
        self.status_lbl.bind(size=self._sync_label_text_size)

        self.chars_lbl = Label(
            text="0 симв.",
            halign='right',
            valign='middle',
            font_size=sp(12),
            color=(0.62, 0.69, 0.78, 1),
            size_hint_x=0.34,
        )
        self.chars_lbl.bind(size=self._sync_label_text_size)

        top_info.add_widget(self.status_lbl)
        top_info.add_widget(self.chars_lbl)
        root.add_widget(top_info)

        self.progress_bar = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(5))
        root.add_widget(self.progress_bar)

        # Панель инструментов над текстом
        text_tools = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(5))
        paste_btn = make_flat_button("Вставить", (0.20, 0.25, 0.34, 1), 0.21, font_sp=12)
        paste_btn.bind(on_press=self.paste_text)

        copy_btn = make_flat_button("Копир.", (0.20, 0.25, 0.34, 1), 0.19, font_sp=12)
        copy_btn.bind(on_press=self.copy_text)

        clear_btn = make_flat_button("Очист.", (0.26, 0.23, 0.30, 1), 0.19, font_sp=12)
        clear_btn.bind(on_press=self.clear_text)

        clean_btn = make_flat_button("Чистка", (0.20, 0.30, 0.36, 1), 0.20, font_sp=12)
        clean_btn.bind(on_press=self.clean_text)

        save_txt_btn = make_flat_button("В .TXT", (0.22, 0.33, 0.28, 1), 0.21, font_sp=12)
        save_txt_btn.bind(on_press=self.save_text_to_downloads)

        text_tools.add_widget(paste_btn)
        text_tools.add_widget(copy_btn)
        text_tools.add_widget(clear_btn)
        text_tools.add_widget(clean_btn)
        text_tools.add_widget(save_txt_btn)
        root.add_widget(text_tools)

        # Поле текста
        self.text_input = TextInput(
            hint_text="Введите текст, вставьте или откройте .TXT / .FB2 / .EPUB...",
            size_hint_y=1,
            font_size=sp(15.5),
            padding=[dp(11), dp(11)],
            background_normal='',
            background_active='',
            background_color=(0.14, 0.17, 0.23, 1),
            foreground_color=(0.95, 0.97, 1, 1),
            hint_text_color=(0.50, 0.56, 0.66, 1),
            cursor_color=(0.35, 0.68, 1, 1),
        )
        self.text_input.bind(text=self.on_text_change)
        root.add_widget(self.text_input)

        # Фильтры языка, пола и таймер сна
        filter_box = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(6))
        self.lang_spinner = make_spinner(
            text=cfg.get("lang", "Язык: Все"),
            values=["Язык: Все", "Русский (ru)", "English (en)", "Другие"],
            size_hint_x=0.38,
            font_sp=13,
        )
        self.lang_spinner.bind(text=self.on_filter_or_setting_change)

        self.gender_spinner = make_spinner(
            text=cfg.get("gender", "Пол: Все"),
            values=["Пол: Все", "Женский", "Мужской"],
            size_hint_x=0.32,
            font_sp=13,
        )
        self.gender_spinner.bind(text=self.on_filter_or_setting_change)

        self.timer_spinner = make_spinner(
            text="Таймер: Выкл",
            values=["Таймер: Выкл", "15 мин", "30 мин", "60 мин"],
            size_hint_x=0.30,
            font_sp=13,
        )
        self.timer_spinner.bind(text=self.on_sleep_timer_change)

        filter_box.add_widget(self.lang_spinner)
        filter_box.add_widget(self.gender_spinner)
        filter_box.add_widget(self.timer_spinner)
        root.add_widget(filter_box)

        # Поиск голоса
        self.search_input = TextInput(
            hint_text="Поиск голоса (Svetlana, Dmitry, Aleksandr, local)...",
            multiline=False,
            size_hint_y=None,
            height=dp(40),
            font_size=sp(14),
            padding=[dp(11), dp(9)],
            background_normal='',
            background_active='',
            background_color=(0.14, 0.17, 0.23, 1),
            foreground_color=(0.95, 0.97, 1, 1),
            hint_text_color=(0.50, 0.56, 0.66, 1),
            cursor_color=(0.35, 0.68, 1, 1),
        )
        self.search_input.bind(text=self.apply_filters)
        root.add_widget(self.search_input)

        # Выбор голоса + Избранное + Тест
        voice_box = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        self.voice_spinner = make_spinner(
            text="Загрузка списка голосов...",
            size_hint_x=0.68,
            font_sp=13.5,
        )
        self.voice_spinner.bind(text=self.on_voice_selected)

        self.fav_btn = make_flat_button("*", (0.28, 0.30, 0.38, 1), size_hint_x=0.13, font_sp=16)
        self.fav_btn.bind(on_press=self.toggle_favorite_voice)

        test_btn = make_flat_button("Тест", (0.22, 0.42, 0.62, 1), size_hint_x=0.19, font_sp=13)
        test_btn.bind(on_press=self.test_selected_voice)

        voice_box.add_widget(self.voice_spinner)
        voice_box.add_widget(self.fav_btn)
        voice_box.add_widget(test_btn)
        root.add_widget(voice_box)

        # Скорость
        rate_val = float(cfg.get("rate", 1.0))
        rate_box = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(6))
        self.rate_lbl = Label(
            text=f"Скорость: {rate_val:.1f}x",
            size_hint_x=0.38,
            font_size=sp(13),
            halign='left',
            valign='middle',
            color=(0.86, 0.90, 0.96, 1),
        )
        self.rate_lbl.bind(size=self._sync_label_text_size)
        self.rate_slider = Slider(min=0.5, max=2.0, value=rate_val, step=0.1, size_hint_x=0.62)
        self.rate_slider.bind(value=self.on_rate_change)
        rate_box.add_widget(self.rate_lbl)
        rate_box.add_widget(self.rate_slider)
        root.add_widget(rate_box)

        # Тембр
        pitch_val = float(cfg.get("pitch", 1.0))
        pitch_box = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(6))
        self.pitch_lbl = Label(
            text=f"Тембр: {pitch_val:.2f}",
            size_hint_x=0.38,
            font_size=sp(13),
            halign='left',
            valign='middle',
            color=(0.86, 0.90, 0.96, 1),
        )
        self.pitch_lbl.bind(size=self._sync_label_text_size)
        self.pitch_slider = Slider(min=0.5, max=1.5, value=pitch_val, step=0.05, size_hint_x=0.62)
        self.pitch_slider.bind(value=self.on_pitch_change)
        pitch_box.add_widget(self.pitch_lbl)
        pitch_box.add_widget(self.pitch_slider)
        root.add_widget(pitch_box)

        # Основные кнопки: ряд 1
        btn_row1 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        self.speak_btn = make_flat_button("Озвучить", (0.14, 0.62, 0.34, 1), size_hint_x=0.38)
        self.speak_btn.bind(on_press=self.speak_or_pause)

        stt_btn = make_flat_button("Диктовка", (0.18, 0.46, 0.84, 1), size_hint_x=0.31)
        stt_btn.bind(on_press=self.start_speech_recognition)

        open_book_btn = make_flat_button("Книга/TXT", (0.42, 0.32, 0.78, 1), size_hint_x=0.31)
        open_book_btn.bind(on_press=self.open_book_file)

        btn_row1.add_widget(self.speak_btn)
        btn_row1.add_widget(stt_btn)
        btn_row1.add_widget(open_book_btn)
        root.add_widget(btn_row1)

        # Основные кнопки: ряд 2
        btn_row2 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        save_btn = make_flat_button("Сохранить", (0.80, 0.46, 0.10, 1), size_hint_x=0.40)
        save_btn.bind(on_press=self.save_audio_file)

        share_btn = make_flat_button("Поделиться", (0.15, 0.52, 0.58, 1), size_hint_x=0.34)
        share_btn.bind(on_press=self.share_last_audio)

        stop_btn = make_flat_button("Стоп", (0.76, 0.22, 0.24, 1), size_hint_x=0.26)
        stop_btn.bind(on_press=self.stop_audio)

        btn_row2.add_widget(save_btn)
        btn_row2.add_widget(share_btn)
        btn_row2.add_widget(stop_btn)
        root.add_widget(btn_row2)

        self._loading_config = False

        if HAS_EDGE:
            self._add_default_online_voices()

        if platform == 'android':
            request_permissions([
                Permission.RECORD_AUDIO,
                Permission.INTERNET,
                Permission.WRITE_EXTERNAL_STORAGE,
                Permission.READ_EXTERNAL_STORAGE,
            ])
            activity.bind(on_activity_result=self.on_activity_result)
            self.init_android_tts()

        threading.Thread(target=self.load_edge_voices, daemon=True).start()
        return root

    def _set_keep_screen_on(self, enable: bool):
        if platform == 'android':
            _apply_keep_screen_on(PythonActivity.mActivity, enable)

    def on_stop(self):
        self._set_keep_screen_on(False)

    def _config_path(self) -> str:
        base = self.user_data_dir
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "pro_config.json")

    def _load_config(self) -> dict:
        try:
            path = self._config_path()
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _save_config(self):
        if self._loading_config:
            return
        try:
            voice = self.get_selected_voice()
            vid = voice["id"] if voice else self.saved_voice_id
            data = {
                "voice_id": vid,
                "lang": self.lang_spinner.text,
                "gender": self.gender_spinner.text,
                "rate": round(float(self.rate_slider.value), 2),
                "pitch": round(float(self.pitch_slider.value), 2),
                "favorites": sorted(self.favorite_ids),
            }
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _sync_label_text_size(self, instance, value):
        instance.text_size = value

    def _update_chars_label(self):
        txt = self.text_input.text
        n = len(txt)
        est = estimate_duration_str(n, float(self.rate_slider.value))
        num_str = f"{n:,}".replace(",", " ")
        self.chars_lbl.text = f"{num_str} симв. {est}".strip()

    def on_text_change(self, instance, value):
        self._update_chars_label()

    def set_status(self, msg: str, progress: float | None = None):
        self.status_lbl.text = msg
        if progress is not None:
            self.progress_bar.value = max(0, min(100, progress))

    def _set_play_btn_mode(self, mode: str):
        def _apply(dt):
            if mode == "pause":
                self.speak_btn.text = "Пауза"
                self.speak_btn.background_color = (0.14, 0.52, 0.58, 1)
            elif mode == "resume":
                self.speak_btn.text = "Продолжить"
                self.speak_btn.background_color = (0.76, 0.52, 0.12, 1)
            else:
                self.speak_btn.text = "Озвучить"
                self.speak_btn.background_color = (0.14, 0.62, 0.34, 1)
        Clock.schedule_once(_apply)

    def on_rate_change(self, instance, val):
        self.rate_lbl.text = f"Скорость: {val:.1f}x"
        self._update_chars_label()
        self._save_config()

    def on_pitch_change(self, instance, val):
        self.pitch_lbl.text = f"Тембр: {val:.2f}"
        self._save_config()

    def on_filter_or_setting_change(self, *args):
        self.apply_filters()
        self._save_config()

    def on_sleep_timer_change(self, instance, val):
        if self.sleep_event is not None:
            Clock.unschedule(self.sleep_event)
            self.sleep_event = None
        if val == "Таймер: Выкл":
            if not self.is_running:
                self.set_status("Таймер сна отключён")
            return
        mins = int(val.split()[0])
        self.sleep_event = Clock.schedule_once(self._on_sleep_timer_fire, mins * 60)
        self.set_status(f"Таймер сна установлен на {mins} мин")

    def _on_sleep_timer_fire(self, dt):
        self.sleep_event = None
        self.timer_spinner.text = "Таймер: Выкл"
        self.stop_audio()
        self.set_status("Таймер сна: озвучка остановлена", progress=0)

    def paste_text(self, *args):
        try:
            clip = Clipboard.paste() or ""
            if clip:
                self.text_input.text = clip
                self.set_status(f"Вставлено из буфера ({len(clip)} симв.)")
            else:
                self.set_status("Буфер обмена пуст")
        except Exception as e:
            self.set_status(f"Ошибка буфера: {e}")

    def copy_text(self, *args):
        txt = self.text_input.text
        if not txt:
            self.set_status("Нечего копировать")
            return
        try:
            Clipboard.copy(txt)
            self.set_status("Текст скопирован в буфер")
        except Exception as e:
            self.set_status(f"Ошибка копирования: {e}")

    def clear_text(self, *args):
        self.text_input.text = ""
        self.set_status("Поле очищено", progress=0)

    def clean_text(self, *args):
        txt = self.text_input.text
        if not txt.strip():
            self.set_status("Нет текста для чистки")
            return
        cleaned = clean_text_for_tts(txt)
        diff = len(txt) - len(cleaned)
        self.text_input.text = cleaned
        self.set_status(f"Текст очищен (убрано {max(0, diff)} симв.)")

    def save_text_to_downloads(self, *args):
        txt = self.text_input.text.strip()
        if not txt:
            self.set_status("Введите текст перед сохранением .TXT")
            return
        filename = make_safe_filename(txt, "txt")
        self.set_status("Сохранение .TXT...", progress=40)

        def _worker():
            tdir = self._temp_dir()
            tmp_path = os.path.join(tdir, f"tmp_{int(time.time() * 1000)}.txt")
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(txt)
                saved_info, _ = self._export_to_downloads(tmp_path, filename, "text/plain", remember_audio=False)
                Clock.schedule_once(lambda dt, info=saved_info: self.set_status(f"Текст сохранён: {info}", progress=100))
            except Exception as e:
                Clock.schedule_once(lambda dt, err=str(e): self.set_status(f"Ошибка .TXT: {err}", progress=0))
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()

    def _update_fav_btn_ui(self):
        v = self.get_selected_voice()
        if v and v["id"] in self.favorite_ids:
            self.fav_btn.background_color = (0.85, 0.62, 0.12, 1)
            self.fav_btn.text = "*+"
        else:
            self.fav_btn.background_color = (0.28, 0.30, 0.38, 1)
            self.fav_btn.text = "*"

    def _refresh_voice_labels(self):
        for v in self.all_voices:
            base = v.get("base_label", v["label"])
            v["base_label"] = base
            if v["id"] in self.favorite_ids:
                v["label"] = f"[Избр] {base}"
            else:
                v["label"] = base

    def toggle_favorite_voice(self, *args):
        v = self.get_selected_voice()
        if not v:
            return
        vid = v["id"]
        if vid in self.favorite_ids:
            self.favorite_ids.remove(vid)
            msg = "Убрано из избранного"
        else:
            self.favorite_ids.add(vid)
            msg = "Добавлено в избранное"
        self.saved_voice_id = vid
        self._refresh_voice_labels()
        self._sort_voices()
        self.apply_filters()
        self._select_voice_by_id(vid)
        self._update_fav_btn_ui()
        self._save_config()
        self.set_status(msg)

    def on_voice_selected(self, instance, val):
        v = self.get_selected_voice()
        if v:
            self.saved_voice_id = v["id"]
            self._update_fav_btn_ui()
            self._save_config()

    def _select_voice_by_id(self, vid: str) -> bool:
        for v in self.filtered_voices:
            if v["id"] == vid:
                self.voice_spinner.text = v["label"]
                self._update_fav_btn_ui()
                return True
        return False

    def open_book_file(self, *args):
        if platform == 'android':
            try:
                intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
                intent.addCategory(Intent.CATEGORY_OPENABLE)
                intent.setType("*/*")
                PythonActivity.mActivity.startActivityForResult(intent, self.REQ_CODE_OPEN_BOOK)
            except Exception as e:
                self.set_status(f"Ошибка открытия проводника: {e}")
        else:
            self._open_desktop_book_dialog()

    def _open_desktop_book_dialog(self):
        start_path = "/sdcard" if os.path.exists("/sdcard") else os.path.expanduser("~")
        box = BoxLayout(orientation='vertical', spacing=dp(8), padding=dp(8))
        chooser = FileChooserListView(
            path=start_path,
            filters=["*.txt", "*.TXT", "*.fb2", "*.FB2", "*.epub", "*.EPUB"],
            multiselect=False
        )
        box.add_widget(chooser)

        btn_bar = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel_btn = make_flat_button("Отмена", (0.35, 0.38, 0.45, 1))
        select_btn = make_flat_button("Загрузить", (0.14, 0.62, 0.34, 1))
        btn_bar.add_widget(cancel_btn)
        btn_bar.add_widget(select_btn)
        box.add_widget(btn_bar)

        popup = Popup(title="Выберите .TXT / .FB2 / .EPUB", content=box, size_hint=(0.92, 0.85))
        cancel_btn.bind(on_press=popup.dismiss)

        def _on_select(*_):
            if chooser.selection:
                selected_path = chooser.selection[0]
                popup.dismiss()
                self._load_book_from_local_path(selected_path)

        select_btn.bind(on_press=_on_select)
        popup.open()

    def _load_book_from_local_path(self, file_path: str):
        self.set_status("Чтение файла...", progress=15)

        def _worker():
            try:
                with open(file_path, "rb") as f:
                    raw = f.read()
                name = os.path.basename(file_path)
                content = parse_book_bytes(raw, name)
                Clock.schedule_once(
                    lambda dt, txt=content, fname=name: self._apply_loaded_text(txt, fname)
                )
            except Exception as e:
                Clock.schedule_once(
                    lambda dt, err=str(e): self.set_status(f"Ошибка чтения файла: {err}", progress=0)
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _query_android_filename(self, resolver, uri) -> str:
        try:
            cursor = resolver.query(uri, ["_display_name"], None, None, None)
            if cursor:
                try:
                    if cursor.moveToFirst():
                        name = cursor.getString(0)
                        if name:
                            return str(name)
                finally:
                    cursor.close()
        except Exception:
            pass
        return uri.toString() if uri else "document.txt"

    def _load_book_from_android_uri(self, uri):
        Clock.schedule_once(lambda dt: self.set_status("Чтение книги/файла...", progress=15))

        def _worker():
            try:
                resolver = PythonActivity.mActivity.getContentResolver()
                disp_name = self._query_android_filename(resolver, uri)
                in_stream = resolver.openInputStream(uri)
                if not in_stream:
                    raise RuntimeError("Не удалось открыть поток файла")
                chunks = []
                buf = bytearray(65536)
                try:
                    while True:
                        read_len = in_stream.read(buf)
                        if read_len is None or read_len <= 0:
                            break
                        chunks.append(bytes(buf[:read_len]))
                finally:
                    in_stream.close()

                raw = b"".join(chunks)
                content = parse_book_bytes(raw, disp_name)
                Clock.schedule_once(
                    lambda dt, txt=content, fname=disp_name: self._apply_loaded_text(txt, fname)
                )
            except Exception as e:
                Clock.schedule_once(
                    lambda dt, err=str(e): self.set_status(f"Ошибка чтения файла: {err}", progress=0)
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_loaded_text(self, content: str, source_name: str):
        self.text_input.text = content
        short_name = source_name.split("/")[-1][:28]
        self.set_status(f"Загружен: {short_name} ({len(content):,} симв.)".replace(",", " "), progress=100)

    def _add_default_online_voices(self):
        defaults = [
            ("ru", "Женский", "ru-RU-SvetlanaNeural", "Svetlana"),
            ("ru", "Мужской", "ru-RU-DmitryNeural", "Dmitry"),
            ("en", "Женский", "en-US-JennyNeural", "Jenny"),
            ("en", "Мужской", "en-US-GuyNeural", "Guy"),
        ]
        for lang, gender, voice_id, name in defaults:
            base = f"[Онлайн] {lang.upper()} | {name} ({gender[0]})"
            self.all_voices.append({
                "label": base,
                "base_label": base,
                "type": "online",
                "id": voice_id,
                "lang": lang,
                "gender": gender,
                "priority": 0 if lang == "ru" else 1,
                "obj": None,
            })
        self._refresh_voice_labels()
        self._sort_voices()
        self.apply_filters()

    def init_android_tts(self):
        context = PythonActivity.mActivity
        self.tts_listener = TTSListener(self.on_tts_init)
        self.tts = TextToSpeech(context, self.tts_listener)

    def on_tts_init(self, status):
        if status == TextToSpeech.SUCCESS:
            self.tts_ready = True
            Clock.schedule_once(lambda dt: self.load_offline_voices())
        else:
            Clock.schedule_once(lambda dt: self.set_status("Системный TTS недоступен"))

    def load_offline_voices(self):
        if not self.tts_ready:
            return
        added_any = False
        offline_items = []
        try:
            voices_set = self.tts.getVoices()
            if voices_set:
                iterator = voices_set.iterator()
                while iterator.hasNext():
                    v = iterator.next()
                    name = v.getName()
                    locale_obj = v.getLocale()
                    lang = locale_obj.getLanguage().lower() if locale_obj else "und"
                    if lang == "rus":
                        lang = "ru"
                    elif lang == "eng":
                        lang = "en"
                    lower_name = name.lower()

                    if any(w in lower_name for w in [
                        'female', 'woman', 'irina', 'elena', 'anna', 'svetlana', 'tatiana',
                        'ru-ru-x-ruf', 'ru-ru-x-dfc', 'en-us-x-sfg', 'en-gb-x-gba'
                    ]):
                        gender = "Женский"
                    elif any(w in lower_name for w in [
                        'male', 'man', 'artem', 'alex', 'aleksandr', 'dmitry', 'max', 'evgeniy',
                        'ru-ru-x-rud', 'ru-ru-x-dmc', 'en-us-x-tpd', 'en-gb-x-gbd'
                    ]):
                        gender = "Мужской"
                    else:
                        gender = "Не указан"

                    is_network = "network" in lower_name
                    if lang == "ru" and not is_network:
                        prio = 10
                    elif not is_network:
                        prio = 20
                    elif lang == "ru":
                        prio = 30
                    else:
                        prio = 40

                    base = f"[Офлайн] {lang.upper()} | {name}"
                    offline_items.append({
                        "label": base,
                        "base_label": base,
                        "type": "offline",
                        "id": name,
                        "lang": lang,
                        "gender": gender,
                        "priority": prio,
                        "obj": v,
                    })
                    added_any = True
        except Exception as e:
            self.set_status(f"Ошибка списка офлайн-голосов: {e}")

        if not added_any:
            for code, label_lang in [
                ("ru", "RU"), ("en", "EN"), ("de", "DE"),
                ("fr", "FR"), ("es", "ES"), ("it", "IT"), ("uk", "UK")
            ]:
                base = f"[Офлайн] {label_lang} | Системный ({code})"
                offline_items.append({
                    "label": base,
                    "base_label": base,
                    "type": "offline_locale",
                    "id": code,
                    "lang": code,
                    "gender": "Не указан",
                    "priority": 15 if code == "ru" else 25,
                    "obj": Locale(code),
                })
        else:
            base = "[Офлайн] RU | Системный по умолчанию (ru-RU)"
            offline_items.insert(0, {
                "label": base,
                "base_label": base,
                "type": "offline_locale",
                "id": "ru-RU-default",
                "lang": "ru",
                "gender": "Не указан",
                "priority": 9,
                "obj": Locale("ru", "RU"),
            })

        self.all_voices.extend(offline_items)
        self._refresh_voice_labels()
        self._sort_voices()
        self.apply_filters()

    def _sort_voices(self):
        self.all_voices.sort(
            key=lambda v: (
                0 if v["id"] in self.favorite_ids else 1,
                v.get("priority", 50),
                v["label"],
            )
        )

    def load_edge_voices(self):
        if not HAS_EDGE:
            self.edge_note = f"edge-tts: {EDGE_IMPORT_ERR}" if EDGE_IMPORT_ERR else "edge-tts не найден"
            Clock.schedule_once(lambda dt: self.set_status(self.edge_note))
            return
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            voices = loop.run_until_complete(edge_tts.list_voices())
            loop.close()

            existing_ids = {v["id"] for v in self.all_voices if v["type"] == "online"}
            new_items = []
            for v in voices:
                short_name = v["ShortName"]
                if short_name in existing_ids:
                    continue
                locale_str = v.get("Locale", "")
                lang_code = locale_str.split("-")[0].lower() if locale_str else "und"
                raw_gender = v.get("Gender", "")
                gender = "Женский" if raw_gender == "Female" else ("Мужской" if raw_gender == "Male" else "Не указан")
                friendly = v.get("FriendlyName", short_name).split("-")[0].strip()

                prio = 0 if lang_code == "ru" else (2 if lang_code == "en" else 5)
                base = f"[Онлайн] {locale_str} | {friendly} ({gender[0]})"
                new_items.append({
                    "label": base,
                    "base_label": base,
                    "type": "online",
                    "id": short_name,
                    "lang": lang_code,
                    "gender": gender,
                    "priority": prio,
                    "obj": None,
                })

            def _merge(dt):
                self.edge_note = ""
                self.all_voices.extend(new_items)
                self._refresh_voice_labels()
                self._sort_voices()
                self.apply_filters()

            Clock.schedule_once(_merge)
        except Exception as e:
            self.edge_note = f"Онлайн недоступны ({str(e)[:38]})"
            Clock.schedule_once(lambda dt: self.set_status(self.edge_note))

    def apply_filters(self, *args):
        lang_filter = self.lang_spinner.text
        gender_filter = self.gender_spinner.text
        query = self.search_input.text.strip().lower() if hasattr(self, "search_input") else ""

        result = []
        for v in self.all_voices:
            if lang_filter == "Русский (ru)" and v["lang"] != "ru":
                continue
            elif lang_filter == "English (en)" and v["lang"] != "en":
                continue
            elif lang_filter == "Другие" and v["lang"] in ["ru", "en"]:
                continue

            if gender_filter != "Пол: Все" and v["gender"] != gender_filter:
                continue

            if query and query not in v["label"].lower() and query not in v["id"].lower():
                continue

            result.append(v)

        self.filtered_voices = result
        labels = [v["label"] for v in result]
        self.voice_spinner.values = labels
        if labels:
            if not self._restored_voice and self.saved_voice_id:
                if self._select_voice_by_id(self.saved_voice_id):
                    self._restored_voice = True
            if self.voice_spinner.text not in labels:
                self.voice_spinner.text = labels[0]
            self._update_fav_btn_ui()
            if not self.is_running:
                note = f" | {self.edge_note}" if self.edge_note else ""
                self.set_status(f"Голосов: {len(labels)}{note}")
        else:
            self.voice_spinner.text = "Нет голосов по фильтру"
            self._update_fav_btn_ui()
            if not self.is_running:
                self.set_status("Измените фильтр или поиск")

    def get_selected_voice(self):
        current_label = self.voice_spinner.text
        for v in self.filtered_voices:
            if v["label"] == current_label:
                return v
        return self.filtered_voices[0] if self.filtered_voices else None

    def _temp_dir(self) -> str:
        base = App.get_running_app().user_data_dir
        os.makedirs(base, exist_ok=True)
        return base

    def stop_audio(self, *args):
        self.cancel_event.set()
        self.is_paused = False
        self._set_keep_screen_on(False)
        if self.current_sound:
            try:
                self.current_sound.stop()
                self.current_sound.unload()
            except Exception:
                pass
            self.current_sound = None
        if platform == 'android' and self.tts and self.tts_ready:
            try:
                self.tts.stop()
            except Exception:
                pass
        with self.job_lock:
            self.is_running = False
        self._set_play_btn_mode("play")
        self.set_status("Остановлено", progress=0)

    async def _synth_edge_chunk(self, text: str, voice_id: str, rate_str: str, pitch_str: str, out_path: str, retries: int = 3):
        last_err = None
        for attempt in range(retries):
            if self.cancel_event.is_set():
                raise asyncio.CancelledError("Остановлено пользователем")
            try:
                communicate = edge_tts.Communicate(
                    text=text, voice=voice_id, rate=rate_str, pitch=pitch_str
                )
                await communicate.save(out_path)
                if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                    return
                raise RuntimeError("Пустой аудиофайл от сервиса")
            except Exception as e:
                last_err = e
                if attempt < retries - 1:
                    await asyncio.sleep(0.6 * (attempt + 1))
        raise RuntimeError(str(last_err))

    def _play_mp3_android(self, path: str):
        mp = MediaPlayer()
        try:
            mp.setDataSource(path)
            mp.prepare()
            mp.start()
            while not self.cancel_event.is_set():
                if self.is_paused:
                    try:
                        if mp.isPlaying():
                            mp.pause()
                    except Exception:
                        pass
                    while self.is_paused and not self.cancel_event.is_set():
                        time.sleep(0.15)
                    if self.cancel_event.is_set():
                        break
                    try:
                        mp.start()
                    except Exception:
                        pass
                if not mp.isPlaying() and not self.is_paused:
                    break
                time.sleep(0.15)
        finally:
            try:
                if mp.isPlaying():
                    mp.stop()
            except Exception:
                pass
            try:
                mp.release()
            except Exception:
                pass

    def _play_mp3_desktop(self, path: str):
        done_evt = threading.Event()
        holder = {"snd": None, "pos": 0.0, "paused_flag": False}

        def _start(dt):
            if self.cancel_event.is_set():
                done_evt.set()
                return
            if self.current_sound:
                try:
                    self.current_sound.stop()
                    self.current_sound.unload()
                except Exception:
                    pass
                self.current_sound = None

            snd = SoundLoader.load(path)
            if not snd:
                done_evt.set()
                return

            self.current_sound = snd
            holder["snd"] = snd
            snd.bind(on_stop=lambda inst: None if holder["paused_flag"] else done_evt.set())
            snd.play()

            def _poll(dt2):
                if self.cancel_event.is_set():
                    done_evt.set()
                    return False
                if self.is_paused and not holder["paused_flag"]:
                    holder["paused_flag"] = True
                    try:
                        holder["pos"] = snd.get_pos()
                        snd.stop()
                    except Exception:
                        pass
                    return True
                if not self.is_paused and holder["paused_flag"]:
                    holder["paused_flag"] = False
                    try:
                        snd.play()
                        if holder["pos"] > 0:
                            snd.seek(holder["pos"])
                    except Exception:
                        pass
                    return True
                if not holder["paused_flag"] and snd.state == 'stop' and snd.get_pos() == 0:
                    done_evt.set()
                    return False
                return True

            Clock.schedule_interval(_poll, 0.2)

        Clock.schedule_once(_start)
        while not done_evt.is_set() and not self.cancel_event.is_set():
            time.sleep(0.15)

    def _play_chunk_list_edge(self, chunks: list[str], voice_id: str, rate_str: str, pitch_str: str):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        tdir = self._temp_dir()
        total = len(chunks)
        had_error = False

        try:
            for idx, chunk in enumerate(chunks):
                if self.cancel_event.is_set():
                    break
                while self.is_paused and not self.cancel_event.is_set():
                    time.sleep(0.15)
                if self.cancel_event.is_set():
                    break

                part_path = os.path.join(tdir, f"preview_part_{idx}.mp3")
                pct = ((idx + 0.5) / total) * 100
                Clock.schedule_once(
                    lambda dt, i=idx, t=total, p=pct: self.set_status(
                        f"Синтез {i + 1}/{t}...", progress=p
                    )
                )
                loop.run_until_complete(
                    self._synth_edge_chunk(chunk, voice_id, rate_str, pitch_str, part_path)
                )
                if self.cancel_event.is_set():
                    break

                Clock.schedule_once(
                    lambda dt, i=idx, t=total: self.set_status(
                        f"Воспроизведение {i + 1}/{t}...", progress=((i + 1) / t) * 100
                    )
                )
                if platform == 'android':
                    self._play_mp3_android(part_path)
                else:
                    self._play_mp3_desktop(part_path)

        except asyncio.CancelledError:
            had_error = True
            Clock.schedule_once(lambda dt: self.set_status("Озвучка остановлена", progress=0))
        except Exception as e:
            had_error = True
            Clock.schedule_once(lambda dt, err=str(e): self.set_status(f"Ошибка онлайн TTS: {err}", progress=0))
        finally:
            try:
                loop.close()
            except Exception:
                pass
            with self.job_lock:
                self.is_running = False
                self.is_paused = False
            self._set_keep_screen_on(False)
            self._set_play_btn_mode("play")
            if not had_error and not self.cancel_event.is_set():
                Clock.schedule_once(lambda dt: self.set_status("Озвучка завершена", progress=100))

    def _select_android_voice(self, voice: dict) -> int:
        if voice["type"] == "offline" and voice["obj"] is not None:
            v_code = self.tts.setVoice(voice["obj"])
            if v_code != TextToSpeech.SUCCESS:
                loc = voice["obj"].getLocale()
                if loc is not None:
                    v_code = self.tts.setLanguage(loc)
            return v_code
        elif voice["type"] == "offline_locale" and voice["obj"] is not None:
            return self.tts.setLanguage(voice["obj"])
        return 0

    def _android_speak(self, txt: str, utt_id: str) -> int:
        cs_txt = cast('java.lang.CharSequence', JavaString(txt))
        try:
            return self.tts.speak(cs_txt, TextToSpeech.QUEUE_FLUSH, Bundle(), utt_id)
        except Exception:
            try:
                return self.tts.speak(cs_txt, TextToSpeech.QUEUE_FLUSH, None, utt_id)
            except Exception:
                return self.tts.speak(txt, TextToSpeech.QUEUE_FLUSH, None)

    def _android_synthesize_to_file(self, txt: str, out_p: str, utt_id: str) -> int:
        cs_txt = cast('java.lang.CharSequence', JavaString(txt))
        try:
            return self.tts.synthesizeToFile(cs_txt, Bundle(), File(out_p), utt_id)
        except Exception:
            try:
                return self.tts.synthesizeToFile(cs_txt, None, File(out_p), utt_id)
            except Exception:
                hm = HashMap()
                hm.put("utteranceId", utt_id)
                return self.tts.synthesizeToFile(txt, hm, out_p)

    def _play_chunk_list_android(self, chunks: list[str], voice: dict, speed: float, pitch: float):
        total = len(chunks)
        had_error = False
        idx = 0
        try:
            while idx < total:
                if self.cancel_event.is_set():
                    break
                if self.is_paused:
                    time.sleep(0.15)
                    continue

                chunk = chunks[idx]
                pct = ((idx + 1) / total) * 100
                Clock.schedule_once(
                    lambda dt, i=idx, t=total, p=pct: self.set_status(
                        f"Офлайн озвучка {i + 1}/{t}...", progress=p
                    )
                )

                speak_done = threading.Event()
                speak_res = {"code": -1, "v_code": 0, "eng": "", "err": ""}

                def _trigger_speak(dt, txt=chunk, i=idx):
                    try:
                        try:
                            speak_res["eng"] = str(self.tts.getDefaultEngine())
                        except Exception:
                            pass
                        self.tts.setSpeechRate(float(speed))
                        self.tts.setPitch(float(pitch))
                        speak_res["v_code"] = self._select_android_voice(voice)
                        utt_id = f"utt_{i}_{int(time.time() * 1000)}"
                        speak_res["code"] = self._android_speak(txt, utt_id)
                    except Exception as e:
                        speak_res["code"] = -99
                        speak_res["err"] = str(e).replace("JVM exception occurred: ", "")
                    finally:
                        speak_done.set()

                Clock.schedule_once(_trigger_speak)
                speak_done.wait(timeout=5.0)

                if speak_res["code"] != TextToSpeech.SUCCESS:
                    raise RuntimeError(
                        f"eng={speak_res['eng']} v={speak_res['v_code']} s={speak_res['code']} {speak_res['err']}".strip()
                    )

                time.sleep(0.35)
                max_wait = max(3.0, min(60.0, len(chunk) / (6.0 * max(0.5, speed))))
                waited = 0.35
                paused_mid_chunk = False
                while waited < max_wait and not self.cancel_event.is_set():
                    if self.is_paused:
                        Clock.schedule_once(lambda dt: self.tts.stop())
                        paused_mid_chunk = True
                        break
                    if not self.tts.isSpeaking():
                        break
                    time.sleep(0.2)
                    waited += 0.2

                if not paused_mid_chunk:
                    idx += 1

        except Exception as e:
            had_error = True
            Clock.schedule_once(lambda dt, err=str(e): self.set_status(f"Ошибка офлайн TTS: {err}", progress=0))
        finally:
            with self.job_lock:
                self.is_running = False
                self.is_paused = False
            self._set_keep_screen_on(False)
            self._set_play_btn_mode("play")
            if not had_error and not self.cancel_event.is_set():
                Clock.schedule_once(lambda dt: self.set_status("Офлайн озвучка завершена", progress=100))

    def _start_speaking_text(self, text: str):
        voice = self.get_selected_voice()
        if not voice:
            self.set_status("Голос не выбран")
            return

        with self.job_lock:
            if self.is_running:
                self.set_status("Уже выполняется задача. Нажмите Стоп при необходимости.")
                return
            self.is_running = True
            self.is_paused = False
            self.cancel_event.clear()

        chunks = split_text_for_tts(text, max_chars=2000)
        speed = float(self.rate_slider.value)
        pitch = float(self.pitch_slider.value)

        if voice["type"] == "online":
            if not HAS_EDGE:
                with self.job_lock:
                    self.is_running = False
                self.set_status(f"edge-tts не установлен: {EDGE_IMPORT_ERR}" if EDGE_IMPORT_ERR else "Модуль edge-tts не установлен")
                return
            self._set_keep_screen_on(True)
            self._set_play_btn_mode("pause")
            rate_str = format_edge_rate(speed)
            pitch_str = format_edge_pitch(pitch)
            threading.Thread(
                target=self._play_chunk_list_edge,
                args=(chunks, voice["id"], rate_str, pitch_str),
                daemon=True
            ).start()
        elif platform == 'android' and self.tts and self.tts_ready:
            self._set_keep_screen_on(True)
            self._set_play_btn_mode("pause")
            threading.Thread(
                target=self._play_chunk_list_android,
                args=(chunks, voice, speed, pitch),
                daemon=True
            ).start()
        else:
            with self.job_lock:
                self.is_running = False
            self.set_status("Офлайн Android TTS доступен только на Android")

    def speak_or_pause(self, *args):
        with self.job_lock:
            running = self.is_running

        if running:
            if self.is_paused:
                self.is_paused = False
                self._set_keep_screen_on(True)
                self._set_play_btn_mode("pause")
                self.set_status("Воспроизведение продолжено")
            else:
                self.is_paused = True
                self._set_keep_screen_on(False)
                self._set_play_btn_mode("resume")
                self.set_status("Пауза (нажмите Продолжить)")
            return

        text = self.text_input.text.strip()
        if not text:
            self.set_status("Введите текст для озвучки")
            return
        self._start_speaking_text(text)

    def test_selected_voice(self, *args):
        if self.is_running:
            self.set_status("Остановите текущую озвучку перед тестом")
            return
        v = self.get_selected_voice()
        if not v:
            self.set_status("Голос не выбран")
            return
        sample = "Привет! Это тестовая проверка голоса." if v["lang"] == "ru" else "Hello! This is a voice test."
        self._start_speaking_text(sample)

    def save_audio_file(self, *args):
        text = self.text_input.text.strip()
        if not text:
            self.set_status("Введите текст перед сохранением")
            return

        voice = self.get_selected_voice()
        if not voice:
            self.set_status("Голос не выбран")
            return

        with self.job_lock:
            if self.is_running:
                self.set_status("Уже выполняется задача...")
                return
            self.is_running = True
            self.is_paused = False
            self.cancel_event.clear()

        chunks = split_text_for_tts(text, max_chars=2200)
        speed = float(self.rate_slider.value)
        pitch = float(self.pitch_slider.value)

        if voice["type"] == "online":
            if not HAS_EDGE:
                with self.job_lock:
                    self.is_running = False
                self.set_status(f"edge-tts недоступен: {EDGE_IMPORT_ERR}" if EDGE_IMPORT_ERR else "edge-tts не установлен")
                return
            self._set_keep_screen_on(True)
            rate_str = format_edge_rate(speed)
            pitch_str = format_edge_pitch(pitch)
            filename = make_safe_filename(text, "mp3")
            threading.Thread(
                target=self._save_edge_long_mp3,
                args=(chunks, voice["id"], rate_str, pitch_str, filename),
                daemon=True
            ).start()
        elif platform == 'android' and self.tts and self.tts_ready:
            self._set_keep_screen_on(True)
            filename = make_safe_filename(text, "wav")
            threading.Thread(
                target=self._save_android_long_wav,
                args=(chunks, voice, speed, pitch, filename),
                daemon=True
            ).start()
        else:
            with self.job_lock:
                self.is_running = False
            self.set_status("Выберите онлайн-голос для MP3")

    def _save_edge_long_mp3(self, chunks: list[str], voice_id: str, rate_str: str, pitch_str: str, filename: str):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        tdir = self._temp_dir()
        part_paths: list[str] = []
        merged_path = os.path.join(tdir, f"merged_tmp_{int(time.time() * 1000)}.mp3")
        total = len(chunks)

        try:
            for idx, chunk in enumerate(chunks):
                if self.cancel_event.is_set():
                    raise RuntimeError("Сохранение отменено")
                part_path = os.path.join(tdir, f"chunk_mp3_{idx}.mp3")
                pct = ((idx + 1) / (total + 1)) * 90
                Clock.schedule_once(
                    lambda dt, i=idx, t=total, p=pct: self.set_status(
                        f"Синтез MP3 {i + 1}/{t}...", progress=p
                    )
                )
                loop.run_until_complete(
                    self._synth_edge_chunk(chunk, voice_id, rate_str, pitch_str, part_path)
                )
                part_paths.append(part_path)

            Clock.schedule_once(lambda dt: self.set_status("Склейка MP3 и экспорт...", progress=92))
            concat_mp3_files(part_paths, merged_path)
            saved_info, _ = self._export_to_downloads(merged_path, filename, "audio/mpeg", remember_audio=True)
            Clock.schedule_once(lambda dt, info=saved_info: self._on_save_done(True, info))
        except Exception as e:
            Clock.schedule_once(lambda dt, err=str(e): self._on_save_done(False, err))
        finally:
            for p in part_paths + [merged_path]:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
            try:
                loop.close()
            except Exception:
                pass
            with self.job_lock:
                self.is_running = False
            self._set_keep_screen_on(False)

    def _save_android_long_wav(self, chunks: list[str], voice: dict, speed: float, pitch: float, filename: str):
        tdir = self._temp_dir()
        part_paths: list[str] = []
        merged_path = os.path.join(tdir, f"merged_tmp_{int(time.time() * 1000)}.wav")
        total = len(chunks)

        try:
            for idx, chunk in enumerate(chunks):
                if self.cancel_event.is_set():
                    raise RuntimeError("Сохранение отменено")
                part_path = os.path.join(tdir, f"chunk_wav_{idx}.wav")
                if os.path.exists(part_path):
                    os.remove(part_path)

                pct = ((idx + 1) / (total + 1)) * 90
                Clock.schedule_once(
                    lambda dt, i=idx, t=total, p=pct: self.set_status(
                        f"Синтез WAV {i + 1}/{t}...", progress=p
                    )
                )

                syn_done = threading.Event()
                syn_res = {"code": -1, "err": ""}

                def _trigger_synth(dt, txt=chunk, out_p=part_path, i=idx):
                    try:
                        self.tts.setSpeechRate(float(speed))
                        self.tts.setPitch(float(pitch))
                        self._select_android_voice(voice)
                        utt_id = f"save_{i}_{int(time.time() * 1000)}"
                        syn_res["code"] = self._android_synthesize_to_file(txt, out_p, utt_id)
                    except Exception as e:
                        syn_res["code"] = -99
                        syn_res["err"] = str(e).replace("JVM exception occurred: ", "")
                    finally:
                        syn_done.set()

                Clock.schedule_once(_trigger_synth)
                syn_done.wait(timeout=5.0)

                if syn_res["code"] != TextToSpeech.SUCCESS:
                    raise RuntimeError(f"synthesizeToFile={syn_res['code']} {syn_res['err']}".strip())

                ready = False
                prev_size = -1
                stable_count = 0
                for _ in range(180):
                    if self.cancel_event.is_set():
                        raise RuntimeError("Сохранение отменено")
                    if os.path.exists(part_path):
                        sz = os.path.getsize(part_path)
                        if sz > 100 and sz == prev_size:
                            stable_count += 1
                            if stable_count >= 2:
                                try:
                                    with wave.open(part_path, "rb") as wchk:
                                        if wchk.getnframes() > 0:
                                            ready = True
                                            break
                                except Exception:
                                    pass
                        else:
                            stable_count = 0
                        prev_size = sz
                    time.sleep(0.4)

                if not ready:
                    raise RuntimeError(f"Таймаут синтеза фрагмента {idx + 1}")
                part_paths.append(part_path)

            if len(part_paths) == 1:
                Clock.schedule_once(lambda dt: self.set_status("Экспорт WAV в Загрузки...", progress=92))
                src_for_export = part_paths[0]
            else:
                Clock.schedule_once(lambda dt: self.set_status("Склейка WAV и экспорт...", progress=92))
                concat_wav_files(part_paths, merged_path)
                src_for_export = merged_path

            saved_info, _ = self._export_to_downloads(src_for_export, filename, "audio/wav", remember_audio=True)
            Clock.schedule_once(lambda dt, info=saved_info: self._on_save_done(True, info))
        except Exception as e:
            Clock.schedule_once(lambda dt, err=str(e): self._on_save_done(False, err))
        finally:
            for p in part_paths + [merged_path]:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
            with self.job_lock:
                self.is_running = False
            self._set_keep_screen_on(False)

    def _export_to_downloads(self, src_path: str, filename: str, mime_type: str, remember_audio: bool = True):
        if platform != 'android':
            candidates = [
                "/storage/emulated/0/Download",
                os.path.join(os.path.expanduser("~"), "Downloads"),
            ]
            downloads_dir = candidates[0] if os.path.exists("/storage/emulated/0/Download") else candidates[1]
            os.makedirs(downloads_dir, exist_ok=True)
            dst_path = os.path.join(downloads_dir, filename)
            shutil.copyfile(src_path, dst_path)
            if remember_audio:
                self.last_saved_local_path = dst_path
                self.last_saved_mime = mime_type
            return dst_path, None

        sdk_int = BuildVersion.SDK_INT
        context = PythonActivity.mActivity
        resolver = context.getContentResolver()

        if sdk_int >= 29:
            MediaStoreDownloads = autoclass('android.provider.MediaStore$Downloads')
            Files = autoclass('java.nio.file.Files')
            values = ContentValues()
            values.put("_display_name", str(filename))
            values.put("mime_type", str(mime_type))
            values.put("relative_path", "Download")

            uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
            if not uri:
                raise RuntimeError("Не удалось создать запись в MediaStore.Downloads")

            out_stream = resolver.openOutputStream(uri)
            if not out_stream:
                raise RuntimeError("Не удалось открыть поток записи")

            try:
                try:
                    Files.copy(File(src_path).toPath(), out_stream)
                except Exception:
                    with open(src_path, "rb") as f_in:
                        while True:
                            chunk = f_in.read(65536)
                            if not chunk:
                                break
                            out_stream.write(chunk)
                out_stream.flush()
            finally:
                out_stream.close()

            if remember_audio:
                self.last_saved_android_uri = uri
                self.last_saved_mime = mime_type
            return f"Загрузки/{filename}", uri
        else:
            dl_dir = Environment.getExternalStoragePublicDirectory(
                Environment.DIRECTORY_DOWNLOADS
            ).getAbsolutePath()
            os.makedirs(dl_dir, exist_ok=True)
            dst_path = os.path.join(dl_dir, filename)
            shutil.copyfile(src_path, dst_path)
            if remember_audio:
                self.last_saved_local_path = dst_path
                self.last_saved_mime = mime_type
            return dst_path, None

    def share_last_audio(self, *args):
        if platform != 'android':
            if self.last_saved_local_path:
                self.set_status(f"Файл: {self.last_saved_local_path}")
            else:
                self.set_status("Сначала сохраните аудио")
            return

        if self.last_saved_android_uri is None and not self.last_saved_local_path:
            self.set_status("Сначала нажмите 'Сохранить', затем 'Поделиться'")
            return

        try:
            share_uri = self.last_saved_android_uri
            if share_uri is None and self.last_saved_local_path:
                share_uri = Uri.fromFile(File(self.last_saved_local_path))

            intent = Intent(Intent.ACTION_SEND)
            intent.setType(self.last_saved_mime or "audio/*")
            intent.putExtra(Intent.EXTRA_STREAM, cast('android.os.Parcelable', share_uri))
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            try:
                title_cs = cast('java.lang.CharSequence', JavaString("Поделиться аудио"))
                chooser = Intent.createChooser(intent, title_cs)
                chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                PythonActivity.mActivity.startActivity(chooser)
            except Exception:
                PythonActivity.mActivity.startActivity(intent)
        except Exception as e:
            clean_err = str(e).replace("JVM exception occurred: ", "")
            self.set_status(f"Ошибка отправки: {clean_err}")

    def _on_save_done(self, ok: bool, info: str):
        if ok:
            self.set_status(f"Сохранено: {info}", progress=100)
        else:
            clean_err = info.replace("JVM exception occurred: ", "")
            self.set_status(f"Ошибка сохранения: {clean_err}", progress=0)

    def start_speech_recognition(self, *args):
        if platform != 'android':
            self.set_status("Распознавание речи доступно на Android")
            return
        try:
            intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            intent.putExtra(
                RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM
            )
            if self.lang_spinner.text == "Русский (ru)":
                intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ru-RU")
            elif self.lang_spinner.text == "English (en)":
                intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US")
            intent.putExtra(RecognizerIntent.EXTRA_PROMPT, "Говорите...")
            PythonActivity.mActivity.startActivityForResult(intent, self.REQ_CODE_SPEECH)
        except Exception as e:
            self.set_status(f"Ошибка запуска микрофона: {e}")

    def on_activity_result(self, request_code, result_code, data):
        if request_code == self.REQ_CODE_OPEN_BOOK:
            if result_code == -1 and data is not None:
                uri = data.getData()
                if uri is not None:
                    self._load_book_from_android_uri(uri)
                else:
                    Clock.schedule_once(lambda dt: self.set_status("Файл не выбран"))
            else:
                Clock.schedule_once(lambda dt: self.set_status("Выбор файла отменён"))
            return

        if request_code == self.REQ_CODE_SPEECH:
            if result_code == -1 and data is not None:
                matches = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
                if matches and matches.size() > 0:
                    recognized = matches.get(0)

                    def _apply_stt(dt, txt=recognized):
                        current = self.text_input.text
                        self.text_input.text = f"{current} {txt}".strip() if current else txt
                        self.set_status("Текст распознан")

                    Clock.schedule_once(_apply_stt)
            else:
                Clock.schedule_once(lambda dt: self.set_status("Распознавание отменено"))


if __name__ == '__main__':
    VoiceStudioApp().run()