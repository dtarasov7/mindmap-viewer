#!/usr/bin/env python3
"""Terminal mindmap viewer for Markmap and PlantUML mindmaps.

The renderer is fully local and text-based. It supports:
- Markmap-style Markdown bullet trees (`.mm`)
- PlantUML mindmaps (`@startmindmap`, `@startwbs`)
- Level folding on keys `2`..`5`
- Presentation mode on `m`, navigation on `n` / `p`
- Scrolling with arrows or hjkl
- Horizontal scrolling when text does not fit
- Indentation zoom with `+` / `-`

Run:
    python3 mindmap-viewer.py path/to/file.mm
    python3 mindmap-viewer.py path/to/file.puml
"""

from __future__ import annotations

import argparse
import curses
import hashlib
import json
import mimetypes
import re
import sys
import textwrap
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable

__VERSION__ = "1.1.0"
__AUTHOR__ = "Tarasov Dmitry"

NODE_ID = 0
WEB_ASSETS_DIR = Path(__file__).with_name("web")
EXPECTED_VENDOR_ASSETS = {
    "vendor/d3.min.js": {
        "size": 279633,
        "sha256": "d6b03aefc9f6c44c7bc78713679c78c295028fa914319119e5cc4b4954855b1c",
        "version": "d3 7.8.5",
    },
    "vendor/markmap-view.js": {
        "size": 51039,
        "sha256": "15972120528016684a1aa207c2f80a4b0d982496af7b66aa5c61a32c99ffe90b",
        "version": "markmap-view 0.15.4",
    },
    "vendor/markmap-lib.js": {
        "size": 311439,
        "sha256": "d51aa9cce30904bf8242b1647ef760b0cc2951e9639a9b2695fa2ee8d76ed33c",
        "version": "markmap-lib 0.15.4",
    },
}


def next_node_id() -> int:
    global NODE_ID
    NODE_ID += 1
    return NODE_ID


@dataclass
class Node:
    """Tree node for a parsed mindmap item.

    Args:
        content (str): Node text, possibly split into multiple visual lines.
        children (list[Node]): Child nodes in source order.
        node_id (int): Stable runtime id used for selection and highlighting.

    Returns:
        Node: Dataclass instance representing one mindmap topic.
    """

    # EN: Raw node content after input normalization.
    # RU: Текст узла после нормализации входного формата.
    content: str
    # EN: Child topics in logical tree order.
    # RU: Дочерние темы в логическом порядке дерева.
    children: list["Node"] = field(default_factory=list)
    # EN: Runtime-only identifier used by the renderer.
    # RU: Идентификатор времени выполнения, используемый рендерером.
    node_id: int = field(default_factory=next_node_id)


@dataclass
class LayoutNode:
    """Measured node box used by the layout engine.

    Args:
        node (Node): Source tree node.
        depth (int): Tree depth starting from 1 at the root.
        x (int): Left coordinate of the node text block.
        width (int): Rendered width of the node text block.
        height (int): Rendered height of the node text block.
        subtree_height (int): Total height reserved for the node subtree.
        node_top (int): Vertical offset of the node box inside its subtree box.
        display_lines (list[str]): Wrapped lines rendered for the node text.
        visible_children (list[LayoutNode]): Child layout boxes that remain expanded.
        child_tops (list[int]): Vertical offsets of children inside the subtree box.

    Returns:
        LayoutNode: Measured layout information for a visible node.
    """

    node: Node
    depth: int
    x: int
    width: int
    height: int
    subtree_height: int
    node_top: int
    display_lines: list[str]
    visible_children: list["LayoutNode"]
    child_tops: list[int]


@dataclass
class Scene:
    """Final 2D scene assembled for terminal drawing.

    Args:
        width (int): Scene width in terminal cells.
        height (int): Scene height in terminal rows.
        line_masks (dict[tuple[int, int], int]): Connectivity mask per line cell.
        line_depths (dict[tuple[int, int], int]): Branch depth used for line coloring.
        texts (list[tuple[int, int, str, int, int]]): Positioned text runs.
        node_boxes (dict[int, tuple[int, int, int, int, int]]): Positioned node boxes by id.

    Returns:
        Scene: Render-ready 2D representation of the current mindmap view.
    """

    width: int
    height: int
    line_masks: dict[tuple[int, int], int]
    line_depths: dict[tuple[int, int], int]
    texts: list[tuple[int, int, str, int, int]]
    node_boxes: dict[int, tuple[int, int, int, int, int]]


def node_to_dict(node: "Node") -> dict[str, object]:
    """Convert the runtime node tree to a JSON-serializable dictionary.

    Args:
        node (Node): Tree node to serialize.

    Returns:
        dict[str, object]: Nested dictionary used by the web viewer API.
    """

    return {
        "node_id": node.node_id,
        "content": node.content,
        "children": [node_to_dict(child) for child in node.children],
    }


#
# EN:
# The web mode is intentionally built as a very small self-contained HTTP layer.
# Python remains responsible for parsing the source file and normalizing it into
# one shared tree model. The browser is then given only:
# - static assets (`index.html`, `app.js`)
# - the parsed tree as JSON (`/api/tree`)
# - the raw source text (`/api/source`)
#
# This keeps the frontend thin and avoids re-implementing format-specific
# parsing logic in JavaScript.
#
# RU:
# Web-режим намеренно построен как очень маленький самодостаточный HTTP-слой.
# Python остается ответственным за разбор исходного файла и нормализацию его в
# единую модель дерева. После этого браузеру отдаются только:
# - статические assets (`index.html`, `app.js`)
# - распарсенное дерево в JSON (`/api/tree`)
# - исходный текст файла (`/api/source`)
#
# Такой подход делает frontend тонким и избавляет от повторной реализации
# форматно-зависимого парсинга на JavaScript.
#
def load_web_assets() -> tuple[str, str]:
    """Load the static HTML and JS assets used by `--web`.

    Args:
        None

    Returns:
        tuple[str, str]: HTML document and JavaScript application code.

    Raises:
        FileNotFoundError: If one of the expected web asset files is missing.
        OSError: If the files cannot be read.
    """

    index_html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (WEB_ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    return index_html, app_js


def load_web_asset_bytes(relative_path: str) -> tuple[bytes, str]:
    """Load an arbitrary static web asset from the local `web/` directory.

    Args:
        relative_path (str): Request path relative to `WEB_ASSETS_DIR`.

    Returns:
        tuple[bytes, str]: Raw file bytes and detected content type.

    Raises:
        FileNotFoundError: If the requested asset does not exist.
        ValueError: If the path escapes the `web/` directory.
        OSError: If the file cannot be read.
    """

    asset_path = (WEB_ASSETS_DIR / relative_path).resolve()
    web_root = WEB_ASSETS_DIR.resolve()
    if web_root not in asset_path.parents and asset_path != web_root:
        raise ValueError("Requested asset path escapes the web root.")

    if not asset_path.is_file():
        raise FileNotFoundError(relative_path)

    content_type, _encoding = mimetypes.guess_type(str(asset_path))
    return asset_path.read_bytes(), (content_type or "application/octet-stream")


def verify_vendor_assets() -> None:
    """Verify the vendored browser-side JS files by size and SHA-256 checksum.

    Args:
        None

    Returns:
        None

    Raises:
        RuntimeError: If a vendored JS asset is missing or does not match the expected version.
    """

    for relative_path, expected in EXPECTED_VENDOR_ASSETS.items():
        asset_path = WEB_ASSETS_DIR / relative_path
        try:
            payload = asset_path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"Vendor asset check failed for {relative_path}: {exc}") from exc

        actual_size = len(payload)
        actual_sha256 = hashlib.sha256(payload).hexdigest()
        if actual_size != expected["size"] or actual_sha256 != expected["sha256"]:
            raise RuntimeError(
                "Vendor asset check failed for "
                f"{relative_path} ({expected['version']}). "
                f"Expected size={expected['size']} sha256={expected['sha256']}, "
                f"got size={actual_size} sha256={actual_sha256}."
            )


def build_web_payload(
    root: "Node",
    *,
    file_path: Path,
    source_format: str,
    max_text_width: int,
    root_text_width: int,
    layout_mode: str,
    start_presentation: bool,
) -> str:
    """Build the JSON document returned to the browser-side renderer.

    Args:
        root (Node): Parsed mindmap root.
        file_path (Path): Original input file.
        source_format (str): Detected source format.
        max_text_width (int): Wrap width for non-root nodes.
        root_text_width (int): Wrap width for the root node.
        layout_mode (str): Default layout mode.

    Returns:
        str: JSON payload encoded as UTF-8 text.
    """

    #
    # EN:
    # This payload is the contract between the Python backend and the browser.
    # It contains:
    # - file metadata for the toolbar
    # - rendering-related defaults (`layout_mode`, text widths)
    # - startup flags such as `start_presentation`
    # - the full normalized tree
    #
    # RU:
    # Этот payload является контрактом между Python backend-ом и браузером.
    # Он содержит:
    # - метаданные файла для toolbar
    # - значения по умолчанию для рендеринга (`layout_mode`, ширины текста)
    # - стартовые флаги, например `start_presentation`
    # - полное нормализованное дерево
    #
    payload = {
        "file_name": file_path.name,
        "file_path": str(file_path.resolve()),
        "source_format": source_format,
        "layout_mode": layout_mode,
        "max_text_width": max_text_width,
        "root_text_width": root_text_width,
        "start_presentation": start_presentation,
        "tree": node_to_dict(root),
    }
    return json.dumps(payload, ensure_ascii=False)


def make_web_handler(index_html: str, app_js: str, tree_payload: str, source_text: str) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to one input file and one page app.

    Args:
        index_html (str): Web shell document.
        app_js (str): Browser-side renderer and interaction code.
        tree_payload (str): JSON document with the parsed mindmap tree.
        source_text (str): Original source text returned by the raw endpoint.

    Returns:
        type[BaseHTTPRequestHandler]: Handler class ready for `ThreadingHTTPServer`.
    """

    #
    # EN:
    # The handler is created as a closure so it can capture the already loaded
    # assets and the already parsed tree. This avoids re-reading files or
    # re-parsing the input on every request.
    #
    # RU:
    # Handler создается как closure, чтобы захватить уже загруженные assets и
    # уже распарсенное дерево. Это позволяет не перечитывать файлы и не
    # выполнять повторный парсинг входного mindmap на каждом HTTP-запросе.
    #
    class MindmapWebHandler(BaseHTTPRequestHandler):
        server_version = "MindmapViewerHTTP/1.0"

        def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
            self._dispatch(include_body=True)

        def do_HEAD(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
            self._dispatch(include_body=False)

        def log_message(self, fmt: str, *args: object) -> None:
            sys.stderr.write(
                f'[{self.log_date_time_string()}] {self.client_address[0]} "{fmt % args}"\n'
            )

        def _dispatch(self, *, include_body: bool) -> None:
            #
            # EN:
            # Only a very small set of routes is exposed:
            # - `/` and `/index.html` for the page shell
            # - `/app.js` for browser logic
            # - `/api/tree` for normalized parsed data
            # - `/api/source` for raw source viewing/debugging
            #
            # Anything else is rejected with 404 on purpose.
            #
            # RU:
            # Экспортируется только очень маленький набор маршрутов:
            # - `/` и `/index.html` для shell-страницы
            # - `/app.js` для browser logic
            # - `/api/tree` для нормализованных распарсенных данных
            # - `/api/source` для просмотра и отладки исходного текста
            #
            # Все остальные пути намеренно отклоняются с 404.
            #
            path = self.path.split("?", 1)[0]
            if path in {"/", "/index.html"}:
                self._send_text(index_html, "text/html; charset=utf-8", include_body=include_body)
                return
            if path == "/app.js":
                self._send_text(app_js, "application/javascript; charset=utf-8", include_body=include_body)
                return
            if path == "/api/tree":
                self._send_text(tree_payload, "application/json; charset=utf-8", include_body=include_body)
                return
            if path == "/api/source":
                self._send_text(source_text, "text/plain; charset=utf-8", include_body=include_body)
                return
            if path.startswith("/vendor/"):
                relative_path = path[1:] if path.startswith("/") else path
                self._send_asset(relative_path, include_body=include_body)
                return

            self.send_error(404, "Not found")

        def _send_text(self, text: str, content_type: str, *, include_body: bool) -> None:
            #
            # EN:
            # Responses are sent as UTF-8 text with `Cache-Control: no-store`.
            # This is useful during local development because the browser sees
            # fresh HTML/JS/payload content after restart or hard reload.
            #
            # RU:
            # Ответы отдаются как UTF-8 text с `Cache-Control: no-store`.
            # Это удобно при локальной разработке, потому что браузер получает
            # свежие версии HTML/JS/payload после перезапуска или hard reload.
            #
            payload = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if include_body:
                self.wfile.write(payload)

        def _send_asset(self, relative_path: str, *, include_body: bool) -> None:
            """Serve a binary or text static asset from the local `web/` tree.

            Args:
                relative_path (str): Asset path relative to the `web/` directory.
                include_body (bool): Whether to include the response body.

            Returns:
                None
            """

            try:
                payload, content_type = load_web_asset_bytes(relative_path)
            except FileNotFoundError:
                self.send_error(404, "Not found")
                return
            except ValueError:
                self.send_error(403, "Forbidden")
                return

            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if include_body:
                self.wfile.write(payload)

    return MindmapWebHandler


def run_web_server(
    *,
    file_path: Path,
    source_text: str,
    root: "Node",
    source_format: str,
    max_text_width: int,
    root_text_width: int,
    layout_mode: str,
    start_presentation: bool,
    host: str,
    port: int,
) -> int:
    """Run the built-in HTTP server that exposes the graphical web viewer.

    Args:
        file_path (Path): Original input file.
        source_text (str): Raw file contents.
        root (Node): Parsed mindmap tree.
        source_format (str): Detected input format.
        max_text_width (int): Wrap width for non-root nodes.
        root_text_width (int): Wrap width for the root node.
        layout_mode (str): Default layout mode.
        host (str): Interface address for the HTTP server.
        port (int): TCP port for the HTTP server.

    Returns:
        int: Process exit code.
    """

    #
    # EN:
    # Startup sequence for web mode:
    # 1. load static web assets from `web/`
    # 2. build one JSON payload from the already parsed tree
    # 3. create a request handler bound to that in-memory data
    # 4. start `ThreadingHTTPServer`
    #
    # The important design choice here is that the input file is parsed once,
    # before the server starts. Requests only read the prepared in-memory
    # content, which makes the server simple and predictable.
    #
    # RU:
    # Последовательность запуска web-режима:
    # 1. загрузить статические web-assets из `web/`
    # 2. построить один JSON payload из уже распарсенного дерева
    # 3. создать request handler, привязанный к этим данным в памяти
    # 4. запустить `ThreadingHTTPServer`
    #
    # Важное архитектурное решение здесь в том, что входной файл парсится один
    # раз, до старта сервера. HTTP-запросы только читают уже подготовленные
    # данные в памяти, что делает сервер простым и предсказуемым.
    #
    # EN: Vendored browser-side JS is also verified here so the server starts only with the expected pinned versions.
    # RU: Здесь же проверяются завендоренные browser-side JS, чтобы сервер запускался только с ожидаемыми pinned-версиями.
    try:
        verify_vendor_assets()
    except RuntimeError as exc:
        print(f"Error loading vendored web assets: {exc}", file=sys.stderr)
        return 1

    try:
        index_html, app_js = load_web_assets()
    except OSError as exc:
        print(f"Error loading web assets: {exc}", file=sys.stderr)
        return 1

    tree_payload = build_web_payload(
        root,
        file_path=file_path,
        source_format=source_format,
        max_text_width=max_text_width,
        root_text_width=root_text_width,
        layout_mode=layout_mode,
        start_presentation=start_presentation,
    )
    handler = make_web_handler(index_html, app_js, tree_payload, source_text)

    try:
        server = ThreadingHTTPServer((host, port), handler)
    except OSError as exc:
        print(f"Error starting web server on {host}:{port}: {exc}", file=sys.stderr)
        return 1

    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if bound_host in {"0.0.0.0", "::"} else str(bound_host)
    print(
        f"Serving {file_path.name} at http://{display_host}:{bound_port}/ "
        f"(bound to {bound_host}:{bound_port})"
    )
    print("Press Ctrl+C to stop the server.")

    #
    # EN:
    # `serve_forever()` blocks the process until Ctrl+C. This mirrors a simple
    # local development server workflow and avoids adding extra process
    # management complexity.
    #
    # RU:
    # `serve_forever()` блокирует процесс до Ctrl+C. Это соответствует простому
    # сценарию локального development server и не требует дополнительной
    # сложности с управлением процессами.
    #
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 130
    finally:
        server.server_close()


NORTH = 1
SOUTH = 2
WEST = 4
EAST = 8

MASK_TO_CHAR = {
    0: " ",
    EAST: "─",
    WEST: "─",
    EAST | WEST: "─",
    NORTH: "│",
    SOUTH: "│",
    NORTH | SOUTH: "│",
    SOUTH | EAST: "┌",
    SOUTH | WEST: "┐",
    NORTH | EAST: "└",
    NORTH | WEST: "┘",
    SOUTH | EAST | WEST: "┬",
    NORTH | EAST | WEST: "┴",
    NORTH | SOUTH | EAST: "├",
    NORTH | SOUTH | WEST: "┤",
    NORTH | SOUTH | EAST | WEST: "┼",
}


#
# EN:
# Parsing is split into a few small stages:
# 1. normalize raw text details such as inline line breaks
# 2. detect the high-level source format
# 3. extract a flat stream of `(level, text)` items
# 4. build one shared `Node` tree from that stream
#
# This lets Markmap and PlantUML use different lexical rules while still
# converging into the same runtime tree model for TUI and web rendering.
#
# RU:
# Парсинг разбит на несколько небольших стадий:
# 1. нормализовать детали сырого текста, например inline-переносы
# 2. определить верхнеуровневый формат источника
# 3. извлечь плоский поток элементов `(level, text)`
# 4. построить из этого потока единое дерево `Node`
#
# Это позволяет Markmap и PlantUML использовать разные лексические правила,
# но сходиться к одной и той же runtime-модели дерева для TUI и web-рендеринга.
#
def normalize_inline_breaks(text: str) -> str:
    """Normalize inline line-break markers inside source text.

    Args:
        text (str): Raw node text from Markmap or PlantUML.

    Returns:
        str: Text with inline break markers converted to real newlines.
    """

    return text.replace("\\n", "\n").replace("<br>", "\n").replace("<br/>", "\n")


#
# EN:
# Markmap input may come either as plain bullet markdown or wrapped inside a
# fenced code block. The extractor prefers:
# 1. ```markdown fenced block
# 2. generic ``` fenced block
# 3. raw file contents
#
# RU:
# Вход Markmap может приходить либо как обычный bullet-markdown, либо быть
# обернутым в fenced code block. Extractor предпочитает:
# 1. fenced block вида ```markdown
# 2. обычный fenced block ``` 
# 3. сырой текст файла
#
def extract_markmap_content(text: str) -> str:
    """Extract markmap markdown from fenced or plain input text.

    Args:
        text (str): Raw file contents that may contain fenced markdown blocks.

    Returns:
        str: Markdown tree content ready for bullet parsing.

    Raises:
        No explicit exception is raised here; invalid content is handled later.
    """

    lines = text.splitlines()

    def extract_fenced(block_start: str | None) -> str | None:
        # EN: Nested fenced blocks are tracked so inner code blocks do not terminate the outer markdown block too early.
        # RU: Вложенные fenced block отслеживаются, чтобы внутренние code block не закрывали внешний markdown block слишком рано.
        in_block = False
        nested_code_block_count = 0
        content_lines: list[str] = []
        for line in lines:
            trimmed = line.strip()
            if not in_block:
                if block_start is None:
                    if trimmed == "```":
                        in_block = True
                        content_lines = []
                elif trimmed.startswith(block_start):
                    in_block = True
                    content_lines = []
                continue

            if trimmed.startswith("```") and trimmed != "```":
                nested_code_block_count += 1
                content_lines.append(line)
                continue

            if trimmed == "```":
                if nested_code_block_count > 0:
                    nested_code_block_count -= 1
                    content_lines.append(line)
                else:
                    return "\n".join(content_lines).strip()
                continue

            content_lines.append(line)
        return None

    fenced_markdown = extract_fenced("```markdown")
    if fenced_markdown:
        return fenced_markdown

    fenced_plain = extract_fenced(None)
    if fenced_plain:
        return fenced_plain

    return text.strip()


#
# EN:
# This helper converts a flat sequence of indentation/depth markers into a tree.
# The algorithm uses a stack of the current ancestor chain:
# - pop until we find a shallower parent
# - attach the new node to that parent
# - push the new node as the current deepest element
#
# If the input has several roots, a synthetic `Mindmap` root is created so the
# rest of the viewer can still work with one single tree.
#
# RU:
# Этот helper преобразует плоскую последовательность маркеров глубины/отступа
# в дерево. Алгоритм использует стек текущей цепочки предков:
# - выталкивает элементы, пока не найдет более мелкого родителя
# - прикрепляет новый узел к этому родителю
# - помещает новый узел в стек как текущий самый глубокий элемент
#
# Если во входе несколько корней, создается синтетический корень `Mindmap`,
# чтобы остальная часть viewer по-прежнему работала с одним деревом.
#
def build_tree_from_indented_items(items: Iterable[tuple[int, str]]) -> Node:
    """Build a tree from ordered indentation/level pairs.

    Args:
        items (Iterable[tuple[int, str]]): Sequence of `(level_or_indent, text)` items.

    Returns:
        Node: Root node of the constructed tree.

    Raises:
        ValueError: If the input does not contain any nodes.
    """

    stack: list[tuple[int, Node]] = []
    roots: list[Node] = []

    for level_or_indent, content in items:
        node = Node(content=content)
        # EN: Pop until we find the nearest shallower parent.
        # RU: Удаляем элементы, пока не найдём ближайшего родителя меньшей глубины.
        while stack and level_or_indent <= stack[-1][0]:
            stack.pop()

        if stack:
            stack[-1][1].children.append(node)
        else:
            roots.append(node)

        stack.append((level_or_indent, node))

    if not roots:
        raise ValueError("No supported nodes found in the file.")

    if len(roots) == 1:
        return roots[0]

    return Node(content="Mindmap", children=roots)


#
# EN:
# Markmap parsing is intentionally conservative:
# - only bullet nodes are interpreted
# - indentation is preserved as structure
# - non-bullet markdown content is ignored by this parser
#
# This keeps the tree builder simple and predictable for mindmap-style input.
#
# RU:
# Парсер Markmap намеренно консервативен:
# - интерпретируются только bullet-узлы
# - отступы сохраняются как структура дерева
# - остальной markdown-контент этим парсером игнорируется
#
# Это делает построение дерева простым и предсказуемым для mindmap-style input.
#
def parse_markmap(text: str) -> Node:
    """Parse a Markmap-style bullet tree into an internal node tree.

    Args:
        text (str): Raw Markmap file contents or extracted markdown.

    Returns:
        Node: Parsed root node.

    Raises:
        ValueError: If no supported bullet nodes are found.
    """

    content = extract_markmap_content(text)
    items: list[tuple[int, str]] = []

    for raw_line in content.splitlines():
        # EN: Only bullet syntax contributes nodes to the tree.
        # RU: Только bullet-синтаксис порождает узлы дерева.
        match = re.match(r"^([ \t]*)([-+*])\s+(.*)$", raw_line)
        if not match:
            continue

        indent_raw, _, node_text = match.groups()
        indent = 0
        for ch in indent_raw:
            # EN: Tabs are normalized to width 4 so mixed indentation still maps to stable levels.
            # RU: Табуляция нормализуется к ширине 4, чтобы смешанные отступы всё равно давали стабильные уровни.
            indent += 4 if ch == "\t" else 1

        items.append((indent, normalize_inline_breaks(node_text.strip())))

    if not items:
        raise ValueError("No supported Markmap bullet nodes found in the file.")

    return build_tree_from_indented_items(items)


#
# EN:
# PlantUML mindmap parsing uses the count of leading `*` characters as depth.
# Non-structural lines are ignored:
# - `@start...` / `@end...`
# - comments
# - optional `<style>` blocks
#
# This mirrors the subset of PlantUML syntax the viewer explicitly supports.
#
# RU:
# Парсер PlantUML mindmap использует количество ведущих символов `*` как глубину.
# Неструктурные строки игнорируются:
# - `@start...` / `@end...`
# - комментарии
# - необязательные блоки `<style>`
#
# Это повторяет то подмножество синтаксиса PlantUML, которое viewer поддерживает явно.
#
def parse_plantuml_mindmap(text: str) -> Node:
    """Parse a PlantUML mindmap outline into an internal node tree.

    Args:
        text (str): Raw PlantUML mindmap source.

    Returns:
        Node: Parsed root node.

    Raises:
        ValueError: If no supported `*` outline nodes are found.
    """

    items: list[tuple[int, str]] = []
    in_style_block = False

    for raw_line in text.splitlines():
        trimmed = raw_line.strip()
        lower = trimmed.lower()

        # EN: Skip lines that affect PlantUML rendering but do not define logical tree nodes.
        # RU: Пропускаем строки, которые влияют на PlantUML rendering, но не задают логические узлы дерева.
        if not trimmed:
            continue
        if lower.startswith("@start") or lower.startswith("@end"):
            continue
        if trimmed.startswith("'") or trimmed.startswith("//"):
            continue
        if lower == "<style>":
            in_style_block = True
            continue
        if lower == "</style>":
            in_style_block = False
            continue
        if in_style_block:
            continue

        match = re.match(r"^\s*(\*+)\s+(.*)$", raw_line)
        if not match:
            continue

        stars, node_text = match.groups()
        # EN: Star count becomes depth; node text is normalized to real line breaks.
        # RU: Количество звездочек становится глубиной; текст узла нормализуется к реальным переносам строк.
        items.append((len(stars), normalize_inline_breaks(node_text.strip())))

    if not items:
        raise ValueError('The PlantUML mindmap does not contain any supported "*" outline nodes.')

    return build_tree_from_indented_items(items)


#
# EN:
# Format detection is lightweight and heuristic by design.
# Preference order:
# 1. explicit PlantUML start markers
# 2. known file extensions
# 3. fallback regex for markmap-style bullets
#
# RU:
# Определение формата сделано легковесным и эвристическим.
# Порядок предпочтения:
# 1. явные стартовые маркеры PlantUML
# 2. известные расширения файлов
# 3. fallback-regex для markmap-style bullets
#
def detect_format(path: Path, text: str) -> str:
    """Detect whether the input is Markmap or PlantUML mindmap text.

    Args:
        path (Path): Input file path.
        text (str): Raw file contents.

    Returns:
        str: Either `"markmap"` or `"plantuml"`.

    Raises:
        ValueError: If the input does not match a supported format.
    """

    normalized = text.lstrip().lower()
    if normalized.startswith("@startmindmap") or normalized.startswith("@startwbs"):
        return "plantuml"
    if path.suffix.lower() == ".mm":
        return "markmap"
    if path.suffix.lower() in {".puml", ".plant", ".plunt"}:
        return "plantuml"
    if re.search(r"^\s*[-+*]\s+", text, re.MULTILINE):
        return "markmap"
    raise ValueError("Unsupported format. Expected Markmap bullets or PlantUML mindmap.")


class MindmapViewer:
    """Interactive curses-based mindmap viewer.

    Args:
        root (Node): Parsed mindmap root.
        file_path (Path): Original input file path.
        source_format (str): Detected input format name.
        max_text_width (int): Wrap width for non-root nodes.
        root_text_width (int): Wrap width for the central topic.
        layout_mode (str): Layout strategy, either `right` or `both`.

    Returns:
        MindmapViewer: Stateful TUI controller and renderer.
    """

    #
    # EN:
    # `MindmapViewer` is the stateful TUI controller.
    # It combines three responsibilities:
    # 1. hold current interaction state (scroll, fold level, presentation mode)
    # 2. transform the parsed tree into a 2D terminal scene
    # 3. render that scene with curses and react to keyboard input
    #
    # Even though this class is large, the architecture is still layered:
    # tree -> layout -> scene -> curses drawing.
    #
    # RU:
    # `MindmapViewer` — это stateful TUI controller.
    # Он совмещает три ответственности:
    # 1. хранит текущее состояние взаимодействия (scroll, fold level, presentation mode)
    # 2. преобразует распарсенное дерево в 2D-сцену для терминала
    # 3. рисует эту сцену через curses и реагирует на клавиатурный ввод
    #
    # Хотя класс получился большим, архитектура внутри все равно слоистая:
    # tree -> layout -> scene -> curses drawing.
    #
    def __init__(
        self,
        root: Node,
        file_path: Path,
        source_format: str,
        *,
        max_text_width: int,
        root_text_width: int,
        layout_mode: str,
    ) -> None:
        self.root = root
        self.file_path = file_path
        self.source_format = source_format
        self.max_text_width = max_text_width
        self.root_text_width = root_text_width
        self.layout_mode = layout_mode

        # EN: Viewport scroll offsets inside the final scene canvas.
        # RU: Смещения viewport внутри итогового canvas сцены.
        self.offset_y = 0
        self.offset_x = 0
        # EN: Spacing knobs that affect layout density in terminal cells.
        # RU: Параметры интервалов, влияющие на плотность layout в ячейках терминала.
        self.horizontal_spacing = 6
        self.vertical_gap = 1
        # EN: Interaction mode state shared by rendering and input handling.
        # RU: Состояние режимов взаимодействия, общее для рендера и обработки ввода.
        self.current_fold_level: int | None = None
        self.presentation_mode = False
        self.presentation_branch_index = 0
        self.presentation_focus_level = 2
        self.presentation_child_indices: dict[int, int] = {}
        self._presentation_path_cache: list[Node] | None = None
        self._presentation_subtree_ids_cache: set[int] | None = None
        # EN: One-line footer message and "fit on next draw" flag.
        # RU: Однострочное сообщение в footer и флаг "fit при следующем draw".
        self.status_message = ""
        self.pending_fit = True

    @property
    def presentation_branches(self) -> list[Node]:
        return self.root.children

    def active_presentation_branch(self) -> Node | None:
        branches = self.presentation_branches
        if not branches:
            return None
        self.presentation_branch_index %= len(branches)
        return branches[self.presentation_branch_index]

    def _invalidate_presentation_cache(self) -> None:
        self._presentation_path_cache = None
        self._presentation_subtree_ids_cache = None

    def _presentation_path_nodes(self) -> list[Node]:
        if self._presentation_path_cache is not None:
            return self._presentation_path_cache

        path = [self.root]
        branches = self.presentation_branches
        if not branches:
            self._presentation_path_cache = path
            return path

        self.presentation_branch_index %= len(branches)
        current = branches[self.presentation_branch_index]
        path.append(current)

        for level in range(3, self.presentation_focus_level + 1):
            if not current.children:
                break
            index = self.presentation_child_indices.get(level, 0) % len(current.children)
            self.presentation_child_indices[level] = index
            current = current.children[index]
            path.append(current)

        self._presentation_path_cache = path
        return path

    def active_presentation_node_at_level(self, level: int) -> Node | None:
        path = self._presentation_path_nodes()
        if 1 <= level <= len(path):
            return path[level - 1]
        return None

    def active_presentation_node(self) -> Node | None:
        return self.active_presentation_node_at_level(self.presentation_focus_level)

    def _presentation_siblings(self, level: int | None = None) -> list[Node]:
        target_level = level or self.presentation_focus_level
        if target_level == 2:
            return self.presentation_branches
        parent = self.active_presentation_node_at_level(target_level - 1)
        return parent.children if parent else []

    def _presentation_candidate_paths(self, level: int | None = None) -> list[tuple[int, ...]]:
        target_level = level or self.presentation_focus_level
        paths: list[tuple[int, ...]] = []

        def walk(node: Node, depth: int, index_path: tuple[int, ...]) -> None:
            if depth == target_level:
                paths.append(index_path)
                return
            for child_index, child in enumerate(node.children):
                walk(child, depth + 1, index_path + (child_index,))

        walk(self.root, 1, ())
        return paths

    def _current_presentation_index_path(self, level: int | None = None) -> tuple[int, ...]:
        target_level = level or self.presentation_focus_level
        if target_level < 2 or not self.presentation_branches:
            return ()

        branch_count = len(self.presentation_branches)
        self.presentation_branch_index %= branch_count
        path = [self.presentation_branch_index]
        current = self.presentation_branches[self.presentation_branch_index]

        for current_level in range(3, target_level + 1):
            if not current.children:
                break
            child_index = self.presentation_child_indices.get(current_level, 0) % len(current.children)
            self.presentation_child_indices[current_level] = child_index
            path.append(child_index)
            current = current.children[child_index]

        return tuple(path)

    def _apply_presentation_index_path(self, index_path: tuple[int, ...]) -> None:
        if not index_path:
            return

        self.presentation_branch_index = index_path[0]
        self.presentation_child_indices.clear()
        for level, child_index in enumerate(index_path[1:], start=3):
            self.presentation_child_indices[level] = child_index
        self._invalidate_presentation_cache()

    def _presentation_position(self, level: int | None = None) -> tuple[int, int]:
        target_level = level or self.presentation_focus_level
        candidate_paths = self._presentation_candidate_paths(target_level)
        if not candidate_paths:
            return 0, 0
        current_path = self._current_presentation_index_path(target_level)
        try:
            index = candidate_paths.index(current_path)
        except ValueError:
            index = 0
        return index + 1, len(candidate_paths)

    def _collect_subtree_ids(self, node: Node, target: set[int]) -> None:
        target.add(node.node_id)
        for child in node.children:
            self._collect_subtree_ids(child, target)

    def _presentation_subtree_ids(self) -> set[int]:
        if self._presentation_subtree_ids_cache is not None:
            return self._presentation_subtree_ids_cache

        active = self.active_presentation_node()
        subtree_ids: set[int] = set()
        if active is not None:
            self._collect_subtree_ids(active, subtree_ids)
        self._presentation_subtree_ids_cache = subtree_ids
        return subtree_ids

    def _presentation_status_text(self) -> str:
        active = self.active_presentation_node()
        if active is None:
            return f"Presentation level {self.presentation_focus_level} has no nodes"
        position, total = self._presentation_position()
        title = active.content.replace("\n", " / ")
        return f"Presentation L{self.presentation_focus_level} {position}/{total}: {title}"

    #
    # EN:
    # Fold and presentation are mutually exclusive high-level view modes.
    # Entering one mode may disable the other so the visible tree always has
    # one unambiguous expansion policy.
    #
    # RU:
    # Fold и presentation — это взаимоисключающие high-level view modes.
    # При входе в один режим другой может выключаться, чтобы видимое дерево
    # всегда имело одну однозначную политику раскрытия.
    #
    def toggle_fold_level(self, level: int) -> None:
        if self.presentation_mode:
            self.presentation_mode = False
            self._invalidate_presentation_cache()

        if self.current_fold_level is None:
            self.current_fold_level = level
        elif self.current_fold_level >= level:
            self.current_fold_level = level - 1
        else:
            self.current_fold_level = level

        self.status_message = f"Visible up to level {self.current_fold_level or 'all'}"
        self.pending_fit = True

    def reset_view_mode(self) -> None:
        self.current_fold_level = None
        self.presentation_mode = False
        self.presentation_focus_level = 2
        self.presentation_branch_index = 0
        self.presentation_child_indices.clear()
        self._invalidate_presentation_cache()
        self.status_message = "Expanded all levels"
        self.pending_fit = True

    def toggle_presentation(self) -> None:
        if not self.presentation_branches:
            self.status_message = "Presentation mode requires second-level branches"
            return

        self.presentation_mode = not self.presentation_mode
        if self.presentation_mode:
            self.presentation_focus_level = 2
            self.presentation_branch_index = 0
            self.presentation_child_indices.clear()
            self._invalidate_presentation_cache()
            self.status_message = self._presentation_status_text()
        else:
            self._invalidate_presentation_cache()
            self.status_message = "Presentation mode disabled"
        self.pending_fit = True

    def set_presentation_level(self, level: int) -> None:
        if not self.presentation_mode:
            self.status_message = "Presentation mode is not active"
            return

        previous_level = self.presentation_focus_level
        self.presentation_focus_level = level
        self._invalidate_presentation_cache()
        active = self.active_presentation_node()
        if active is None or len(self._presentation_path_nodes()) < level:
            self.presentation_focus_level = previous_level
            self._invalidate_presentation_cache()
            self.status_message = f"No level-{level} nodes under current presentation path"
            return

        self.status_message = self._presentation_status_text()
        self.pending_fit = True

    def step_presentation(self, direction: int) -> None:
        if not self.presentation_mode:
            self.status_message = "Presentation mode is not active"
            return

        candidate_paths = self._presentation_candidate_paths()
        if not candidate_paths:
            self.status_message = f"No presentation nodes at level {self.presentation_focus_level}"
            return

        current_path = self._current_presentation_index_path()
        try:
            current_index = candidate_paths.index(current_path)
        except ValueError:
            current_index = 0

        new_index = (current_index + direction) % len(candidate_paths)
        self._apply_presentation_index_path(candidate_paths[new_index])
        self.status_message = self._presentation_status_text()
        self.pending_fit = True

    def zoom_in(self) -> None:
        if self.horizontal_spacing < 14:
            self.horizontal_spacing += 1
            self.status_message = f"Branch spacing: {self.horizontal_spacing}"
            self.pending_fit = True

    def zoom_out(self) -> None:
        if self.horizontal_spacing > 3:
            self.horizontal_spacing -= 1
            self.status_message = f"Branch spacing: {self.horizontal_spacing}"
            self.pending_fit = True

    def fit(self) -> None:
        self.offset_x = 0
        self.offset_y = 0
        self.pending_fit = True
        self.status_message = "View fitted"

    #
    # EN:
    # Expansion policy is centralized here.
    # - leaves are never "expanded" because they have no children
    # - presentation mode expands only the active level-2 branch
    # - fold mode expands nodes only while `depth < current_fold_level`
    #
    # RU:
    # Политика раскрытия дерева централизована здесь.
    # - листья никогда не считаются "раскрытыми", потому что у них нет детей
    # - hierarchical presentation mode раскрывает путь до фокусного узла и все его потомки
    # - fold mode раскрывает узлы только пока `depth < current_fold_level`
    #
    def _should_expand(self, node: Node, depth: int) -> bool:
        if not node.children:
            return False

        if self.presentation_mode:
            path_ids = {item.node_id for item in self._presentation_path_nodes()}
            subtree_ids = self._presentation_subtree_ids()
            return node.node_id in path_ids or node.node_id in subtree_ids

        if self.current_fold_level is None:
            return True

        return depth < self.current_fold_level

    def _wrap_display_lines(self, text: str, width: int) -> list[str]:
        """Wrap node text to the configured terminal box width.

        Args:
            text (str): Source node text.
            width (int): Maximum line width in terminal cells.

        Returns:
            list[str]: Wrapped visual lines.
        """

        result: list[str] = []
        for paragraph in text.splitlines() or [""]:
            if not paragraph:
                result.append("")
                continue
            wrapped = textwrap.wrap(
                paragraph,
                width=max(1, width),
                replace_whitespace=False,
                drop_whitespace=True,
                break_long_words=True,
                break_on_hyphens=False,
            )
            result.extend(wrapped or [""])
        return result or [""]

    def _node_display_lines(self, node: Node, depth: int, collapsed_here: bool) -> list[str]:
        """Prepare wrapped display lines for a single node box.

        Args:
            node (Node): Source node.
            depth (int): Current tree depth.
            collapsed_here (bool): Whether the node subtree is folded.

        Returns:
            list[str]: Renderable lines for the node box.
        """

        width = self.root_text_width if depth == 1 else self.max_text_width
        lines = self._wrap_display_lines(node.content, width)
        if collapsed_here:
            lines[0] += " …"
        return lines

    #
    # EN:
    # `_layout_node` is the heart of terminal layout.
    # It does not draw anything yet. Instead it measures:
    # - wrapped text size of the current node
    # - which children remain visible
    # - vertical space required by the subtree
    # - where each child subtree begins inside that vertical space
    #
    # The result is a recursive box model (`LayoutNode`) that later stages turn
    # into connector lines and text runs.
    #
    # RU:
    # `_layout_node` — это ядро terminal layout.
    # Метод еще ничего не рисует. Вместо этого он вычисляет:
    # - размер текущего узла после переноса текста
    # - какие дети остаются видимыми
    # - сколько вертикального места требуется поддереву
    # - где внутри этого вертикального пространства начинается каждое дочернее поддерево
    #
    # Результатом является рекурсивная модель блоков (`LayoutNode`), которую
    # следующие стадии уже превращают в линии-связи и текстовые фрагменты.
    #
    def _layout_node(self, node: Node, depth: int, x: int) -> LayoutNode:
        """Measure one node subtree for left-to-right placement.

        Args:
            node (Node): Source node to measure.
            depth (int): Current tree depth.
            x (int): Left x-coordinate for this node box.

        Returns:
            LayoutNode: Measured subtree box rooted at the node.
        """

        collapsed_here = bool(node.children) and not self._should_expand(node, depth)
        display_lines = self._node_display_lines(node, depth, collapsed_here)

        width = max((len(line) for line in display_lines), default=1)
        height = max(1, len(display_lines))
        visible_children = node.children if not collapsed_here else []

        child_layouts: list[LayoutNode] = []
        child_tops: list[int] = []
        if visible_children:
            child_x = x + width + self.horizontal_spacing
            child_layouts = [self._layout_node(child, depth + 1, child_x) for child in visible_children]
            children_total_height = sum(child.subtree_height for child in child_layouts)
            children_total_height += self.vertical_gap * (len(child_layouts) - 1)
        else:
            children_total_height = 0

        subtree_height = max(height, children_total_height)
        node_top = max(0, (subtree_height - height) // 2)

        if child_layouts:
            child_cursor = max(0, (subtree_height - children_total_height) // 2)
            for child in child_layouts:
                child_tops.append(child_cursor)
                child_cursor += child.subtree_height + self.vertical_gap

        return LayoutNode(
            node=node,
            depth=depth,
            x=x,
            width=width,
            height=height,
            subtree_height=subtree_height,
            node_top=node_top,
            display_lines=display_lines,
            visible_children=child_layouts,
            child_tops=child_tops,
        )

    @staticmethod
    def _add_connection(mask_map: dict[tuple[int, int], int], depth_map: dict[tuple[int, int], int], x: int, y: int, bit: int, depth: int) -> None:
        # EN: Line cells are accumulated as bitmasks so multiple segments can meet in one cell.
        # RU: Ячейки линий накапливаются как bitmask, чтобы несколько сегментов могли сходиться в одной точке.
        key = (x, y)
        mask_map[key] = mask_map.get(key, 0) | bit
        depth_map[key] = depth

    def _connect_h(
        self,
        mask_map: dict[tuple[int, int], int],
        depth_map: dict[tuple[int, int], int],
        x1: int,
        x2: int,
        y: int,
        depth: int,
    ) -> None:
        """Draw a horizontal connector segment into the scene graph.

        Args:
            mask_map (dict[tuple[int, int], int]): Connectivity storage.
            depth_map (dict[tuple[int, int], int]): Color depth storage.
            x1 (int): Start x.
            x2 (int): End x.
            y (int): Shared y row.
            depth (int): Branch depth for coloring.
        """

        if x1 == x2:
            return
        if x2 < x1:
            x1, x2 = x2, x1
        for x in range(x1, x2):
            self._add_connection(mask_map, depth_map, x, y, EAST, depth)
            self._add_connection(mask_map, depth_map, x + 1, y, WEST, depth)

    def _connect_v(
        self,
        mask_map: dict[tuple[int, int], int],
        depth_map: dict[tuple[int, int], int],
        x: int,
        y1: int,
        y2: int,
        depth: int,
    ) -> None:
        """Draw a vertical connector segment into the scene graph.

        Args:
            mask_map (dict[tuple[int, int], int]): Connectivity storage.
            depth_map (dict[tuple[int, int], int]): Color depth storage.
            x (int): Shared x column.
            y1 (int): Start y.
            y2 (int): End y.
            depth (int): Branch depth for coloring.
        """

        if y1 == y2:
            return
        if y2 < y1:
            y1, y2 = y2, y1
        for y in range(y1, y2):
            self._add_connection(mask_map, depth_map, x, y, SOUTH, depth)
            self._add_connection(mask_map, depth_map, x, y + 1, NORTH, depth)

    def _build_right_subtree_scene(self, node: Node, depth: int) -> Scene:
        """Build a temporary scene for a subtree growing to the right.

        Args:
            node (Node): Subtree root.
            depth (int): Depth of the subtree root in the full tree.

        Returns:
            Scene: Standalone scene for that subtree.
        """

        #
        # EN:
        # This method converts a measured subtree into a drawable scene fragment.
        # The fragment is always grown to the right first. Later, the same
        # fragment can be mirrored to reuse the exact same layout logic for the
        # left side of a two-sided mindmap.
        #
        # RU:
        # Этот метод превращает измеренное поддерево в drawable fragment сцены.
        # Сначала fragment всегда строится как растущий вправо. Позже тот же
        # fragment можно зеркалить и тем самым переиспользовать ту же layout-логику
        # для левой стороны двусторонней mindmap.
        #
        layout_root = self._layout_node(node, depth, x=0)
        line_masks: dict[tuple[int, int], int] = {}
        line_depths: dict[tuple[int, int], int] = {}
        texts: list[tuple[int, int, str, int, int]] = []
        node_boxes: dict[int, tuple[int, int, int, int, int]] = {}
        bounds_x = 0
        bounds_y = 0

        def walk(layout: LayoutNode, subtree_top: int) -> None:
            nonlocal bounds_x, bounds_y
            node_x = layout.x
            node_y = subtree_top + layout.node_top
            node_boxes[layout.node.node_id] = (node_x, node_y, layout.width, layout.height, layout.depth)

            for line_index, text in enumerate(layout.display_lines):
                text_y = node_y + line_index
                texts.append((node_x, text_y, text, layout.depth, layout.node.node_id))
                bounds_x = max(bounds_x, node_x + len(text))
                bounds_y = max(bounds_y, text_y + 1)

            if layout.visible_children:
                parent_y = node_y + (layout.height // 2)
                parent_anchor_x = node_x + layout.width
                elbow_x = parent_anchor_x + 2
                child_centers: list[int] = []

                for child_layout, child_top_offset in zip(layout.visible_children, layout.child_tops):
                    child_subtree_top = subtree_top + child_top_offset
                    child_box_y = child_subtree_top + child_layout.node_top
                    child_center_y = child_box_y + (child_layout.height // 2)
                    child_centers.append(child_center_y)

                    # EN: Route each child through a shared elbow column.
                    # RU: Каждую дочернюю ветку ведём через общую колонку-перелом.
                    child_entry_x = max(elbow_x, child_layout.x - 2)
                    self._connect_h(line_masks, line_depths, elbow_x, child_entry_x, child_center_y, layout.depth)
                    bounds_x = max(bounds_x, child_entry_x + 1)
                    bounds_y = max(bounds_y, child_center_y + 1)
                    walk(child_layout, child_subtree_top)

                min_child_y = min(child_centers)
                max_child_y = max(child_centers)
                # EN: A parent connects to one shared elbow column, then branches out to children.
                # RU: Родитель соединяется с общей колонкой-переломом, после чего линия расходится к детям.
                self._connect_h(line_masks, line_depths, parent_anchor_x, elbow_x, parent_y, layout.depth)
                self._connect_v(line_masks, line_depths, elbow_x, min(parent_y, min_child_y), max(parent_y, max_child_y), layout.depth)
                bounds_x = max(bounds_x, elbow_x + 1)
                bounds_y = max(bounds_y, max(parent_y, max_child_y) + 1)

        walk(layout_root, subtree_top=0)
        return Scene(
            width=max(1, bounds_x + 2),
            height=max(1, max(bounds_y + 1, layout_root.subtree_height + 2)),
            line_masks=line_masks,
            line_depths=line_depths,
            texts=texts,
            node_boxes=node_boxes,
        )

    @staticmethod
    def _mirror_mask(mask: int) -> int:
        mirrored = mask
        has_east = bool(mask & EAST)
        has_west = bool(mask & WEST)
        mirrored &= ~(EAST | WEST)
        if has_east:
            mirrored |= WEST
        if has_west:
            mirrored |= EAST
        return mirrored

    def _merge_scene(
        self,
        base_masks: dict[tuple[int, int], int],
        base_depths: dict[tuple[int, int], int],
        base_texts: list[tuple[int, int, str, int, int]],
        base_boxes: dict[int, tuple[int, int, int, int, int]],
        scene: Scene,
        *,
        x_offset: int,
        y_offset: int,
        mirror: bool = False,
        mirror_anchor_x: int = 0,
    ) -> None:
        """Merge a subtree scene into the final scene, optionally mirrored.

        Args:
            base_masks (dict[tuple[int, int], int]): Destination connectivity map.
            base_depths (dict[tuple[int, int], int]): Destination depth map.
            base_texts (list[tuple[int, int, str, int, int]]): Destination text runs.
            base_boxes (dict[int, tuple[int, int, int, int, int]]): Destination node boxes.
            scene (Scene): Source subtree scene.
            x_offset (int): Horizontal translation.
            y_offset (int): Vertical translation.
            mirror (bool): Whether to mirror the subtree horizontally.
            mirror_anchor_x (int): Mirror anchor for left-side placement.

        Returns:
            None
        """

        #
        # EN:
        # Scene merging is the composition step between isolated subtree scenes
        # and the final full-screen scene. Mirroring allows one right-growing
        # subtree implementation to serve both left and right halves.
        #
        # RU:
        # Слияние scene — это этап композиции между изолированными сценами
        # поддеревьев и финальной полноэкранной сценой. Зеркалирование позволяет
        # одному implementation для праворастущего поддерева обслуживать и левую,
        # и правую половины карты.
        #
        for (x, y), mask in scene.line_masks.items():
            new_x = (mirror_anchor_x - x) if mirror else (x + x_offset)
            new_y = y + y_offset
            new_mask = self._mirror_mask(mask) if mirror else mask
            depth = scene.line_depths.get((x, y), 1)
            self._add_connection(base_masks, base_depths, new_x, new_y, new_mask, depth)

        for x, y, text, depth, node_id in scene.texts:
            text_x = (mirror_anchor_x - (x + len(text) - 1)) if mirror else (x + x_offset)
            base_texts.append((text_x, y + y_offset, text, depth, node_id))

        for node_id, (x, y, w, h, depth) in scene.node_boxes.items():
            node_x = (mirror_anchor_x - (x + w - 1)) if mirror else (x + x_offset)
            base_boxes[node_id] = (node_x, y + y_offset, w, h, depth)

    def _build_scene(self) -> Scene:
        """Build the full 2D scene for the current folding and layout mode.

        Args:
            None

        Returns:
            Scene: Fully merged scene ready for terminal painting.
        """

        #
        # EN:
        # `_build_scene` is the top-level scene assembler.
        # It decides:
        # - whether the map is one-sided or two-sided
        # - how second-level branches are split between left and right
        # - where the root is placed relative to both halves
        # - how subtree fragments are merged into one final scene
        #
        # RU:
        # `_build_scene` — это верхнеуровневый сборщик итоговой сцены.
        # Он определяет:
        # - будет ли карта односторонней или двусторонней
        # - как ветки второго уровня делятся между левой и правой сторонами
        # - где размещается корень относительно обеих половин
        # - как fragment-ы поддеревьев объединяются в одну финальную сцену
        #
        root_lines = self._node_display_lines(self.root, 1, collapsed_here=False)
        root_width = max((len(line) for line in root_lines), default=1)
        root_height = len(root_lines)

        if self.layout_mode == "both" and self.root.children:
            split_index = (len(self.root.children) + 1) // 2
            right_nodes = self.root.children[:split_index]
            left_nodes_original = self.root.children[split_index:]
            # EN: Reverse the left half so the traversal remains clockwise.
            # RU: Разворачиваем левую половину, чтобы обход оставался по часовой стрелке.
            left_nodes_display = list(reversed(left_nodes_original))
        else:
            right_nodes = self.root.children
            left_nodes_original = []
            left_nodes_display = []

        right_scenes = [(node, self._build_right_subtree_scene(node, 2)) for node in right_nodes]
        left_scenes = [(node, self._build_right_subtree_scene(node, 2)) for node in left_nodes_display]

        right_width = max((scene.width for _, scene in right_scenes), default=0)
        left_width = max((scene.width for _, scene in left_scenes), default=0)
        right_total_height = sum(scene.height for _, scene in right_scenes) + self.vertical_gap * max(0, len(right_scenes) - 1)
        left_total_height = sum(scene.height for _, scene in left_scenes) + self.vertical_gap * max(0, len(left_scenes) - 1)

        inner_height = max(root_height, right_total_height, left_total_height, 1)
        total_height = inner_height + 2
        root_x = left_width + self.horizontal_spacing + 2
        root_y = 1 + max(0, (inner_height - root_height) // 2)

        line_masks: dict[tuple[int, int], int] = {}
        line_depths: dict[tuple[int, int], int] = {}
        texts: list[tuple[int, int, str, int, int]] = []
        node_boxes: dict[int, tuple[int, int, int, int, int]] = {
            self.root.node_id: (root_x, root_y, root_width, root_height, 1)
        }

        for index, text in enumerate(root_lines):
            texts.append((root_x, root_y + index, text, 1, self.root.node_id))

        bounds_x = root_x + root_width + 2
        bounds_y = root_y + root_height + 1

        def stack_top(total_height_value: int) -> int:
            return 1 + max(0, (inner_height - total_height_value) // 2)

        right_y = stack_top(right_total_height)
        for node, scene in right_scenes:
            child_offset_x = root_x + root_width + self.horizontal_spacing
            self._merge_scene(line_masks, line_depths, texts, node_boxes, scene, x_offset=child_offset_x, y_offset=right_y)
            right_y += scene.height + self.vertical_gap
            bounds_x = max(bounds_x, child_offset_x + scene.width + 1)
            bounds_y = max(bounds_y, right_y)

            child_box = node_boxes[node.node_id]
            parent_center_y = root_y + (root_height // 2)
            child_center_y = child_box[1] + (child_box[3] // 2)
            parent_anchor_x = root_x + root_width
            elbow_x = parent_anchor_x + 2
            child_entry_x = max(elbow_x, child_box[0] - 2)
            self._connect_h(line_masks, line_depths, parent_anchor_x, elbow_x, parent_center_y, 1)
            self._connect_v(line_masks, line_depths, elbow_x, parent_center_y, child_center_y, 1)
            self._connect_h(line_masks, line_depths, elbow_x, child_entry_x, child_center_y, 1)

        left_y = stack_top(left_total_height)
        for node, scene in left_scenes:
            anchor_x = root_x - self.horizontal_spacing - 1
            # EN: The left side reuses the right-growing subtree and mirrors it around the anchor.
            # RU: Левая сторона использует тот же правый layout, но зеркалится относительно якоря.
            self._merge_scene(
                line_masks,
                line_depths,
                texts,
                node_boxes,
                scene,
                x_offset=0,
                y_offset=left_y,
                mirror=True,
                mirror_anchor_x=anchor_x,
            )
            left_y += scene.height + self.vertical_gap
            bounds_y = max(bounds_y, left_y)

            child_box = node_boxes[node.node_id]
            parent_center_y = root_y + (root_height // 2)
            child_center_y = child_box[1] + (child_box[3] // 2)
            parent_anchor_x = root_x - 1
            elbow_x = parent_anchor_x - 2
            child_entry_x = child_box[0] + child_box[2] + 1
            self._connect_h(line_masks, line_depths, child_entry_x, elbow_x, child_center_y, 1)
            self._connect_v(line_masks, line_depths, elbow_x, parent_center_y, child_center_y, 1)
            self._connect_h(line_masks, line_depths, elbow_x, parent_anchor_x, parent_center_y, 1)

        total_width = max(bounds_x, root_x + root_width + self.horizontal_spacing + right_width + 2)
        return Scene(
            width=max(1, total_width),
            height=max(1, total_height),
            line_masks=line_masks,
            line_depths=line_depths,
            texts=texts,
            node_boxes=node_boxes,
        )

    def _target_center_y(self, scene: Scene) -> int:
        # EN: In presentation mode we center the active focus node; otherwise we center the root.
        # RU: В presentation mode центрируем активный фокусный узел; иначе центрируем корень.
        if self.presentation_mode:
            active = self.active_presentation_node()
            if active and active.node_id in scene.node_boxes:
                _, y, _, h, _ = scene.node_boxes[active.node_id]
                return y + (h // 2)

        root_box = scene.node_boxes.get(self.root.node_id)
        if root_box:
            _, y, _, h, _ = root_box
            return y + (h // 2)

        return 0

    def clamp_offsets(self, display_height: int, display_width: int, scene: Scene) -> None:
        # EN: Scrolling is clamped to scene bounds so the viewport never points outside the canvas.
        # RU: Прокрутка ограничивается границами scene, чтобы viewport не уходил за пределы canvas.
        max_y = max(0, scene.height - display_height)
        self.offset_y = max(0, min(self.offset_y, max_y))

        max_x = max(0, scene.width - display_width)
        self.offset_x = max(0, min(self.offset_x, max_x))

    def _blit_text(
        self,
        stdscr: curses.window,
        text: str,
        screen_y: int,
        screen_x: int,
        width: int,
        attrs: int,
    ) -> None:
        if screen_x >= width:
            return
        if screen_x < 0:
            text = text[-screen_x :]
            screen_x = 0
        if not text:
            return
        stdscr.addnstr(screen_y, screen_x, text, width - screen_x, attrs)

    def draw(self, stdscr: curses.window) -> None:
        """Render the current scene into the curses screen.

        Args:
            stdscr (curses.window): Active curses screen.

        Returns:
            None
        """

        #
        # EN:
        # Drawing pipeline for one frame:
        # 1. build the current scene from tree + viewer state
        # 2. optionally perform a "fit" recentering pass
        # 3. draw connector characters
        # 4. draw text runs on top of them
        # 5. draw title and footer bars
        #
        # RU:
        # Конвейер рисования одного кадра:
        # 1. построить текущую scene из дерева и состояния viewer
        # 2. при необходимости выполнить "fit" и перецентрировать viewport
        # 3. нарисовать символы линий-связей
        # 4. поверх них нарисовать текстовые фрагменты
        # 5. вывести title и footer bar
        #
        curses.curs_set(0)
        stdscr.erase()

        height, width = stdscr.getmaxyx()
        if height < 4 or width < 20:
            stdscr.addnstr(0, 0, "Terminal is too small", width - 1, curses.A_BOLD)
            stdscr.refresh()
            return

        display_height = height - 2
        display_width = width
        scene = self._build_scene()

        if self.pending_fit:
            self.offset_x = 0
            self.offset_y = max(0, self._target_center_y(scene) - max(1, display_height // 2))
            self.pending_fit = False

        self.clamp_offsets(display_height, display_width, scene)

        title_parts = [self.file_path.name, self.source_format]
        title_parts.append(self.layout_mode)
        if self.presentation_mode:
            position, total = self._presentation_position()
            title_parts.append(f"presentation L{self.presentation_focus_level} {position}/{max(1, total)}")
        elif self.current_fold_level is not None:
            title_parts.append(f"level {self.current_fold_level}")
        else:
            title_parts.append("all levels")
        title_parts.append(f"scroll y={self.offset_y} x={self.offset_x}")
        title = " | ".join(title_parts)
        stdscr.addnstr(0, 0, title.ljust(width), width - 1, curses.A_REVERSE)

        active_node = self.active_presentation_node()
        active_node_id = active_node.node_id if active_node else None
        active_path_ids = {node.node_id for node in self._presentation_path_nodes()} if self.presentation_mode else set()

        for (x, y), mask in scene.line_masks.items():
            screen_x = x - self.offset_x
            screen_y = y - self.offset_y + 1
            if not (0 <= screen_x < display_width and 1 <= screen_y < height - 1):
                continue

            attrs = curses.A_DIM
            depth = scene.line_depths.get((x, y), 1)
            if curses.has_colors():
                attrs = curses.color_pair(1 + ((depth - 1) % 6))
            stdscr.addch(screen_y, screen_x, MASK_TO_CHAR.get(mask, "┼"), attrs)

        for x, y, text, depth, node_id in scene.texts:
            screen_y = y - self.offset_y + 1
            if not (1 <= screen_y < height - 1):
                continue

            attrs = curses.A_NORMAL
            if curses.has_colors():
                attrs |= curses.color_pair(1 + ((depth - 1) % 6))
            if node_id == active_node_id or node_id in active_path_ids:
                attrs |= curses.A_BOLD
            elif depth == 1:
                attrs |= curses.A_BOLD

            visible_text = text[self.offset_x - x :] if self.offset_x > x else text
            screen_x = x - self.offset_x
            self._blit_text(stdscr, visible_text, screen_y, screen_x, width, attrs)

        help_text = (
            self.status_message
            if self.status_message
            else "q quit | arrows/hjkl scroll | 2-5 levels/focus | 0 expand | m presentation | n/p next-prev | +/- spacing | f fit"
        )
        stdscr.addnstr(height - 1, 0, help_text.ljust(width), width - 1, curses.A_REVERSE)
        stdscr.refresh()

    def run(self, stdscr: curses.window) -> None:
        """Run the interactive curses event loop.

        Args:
            stdscr (curses.window): Active curses screen.

        Returns:
            None

        Raises:
            No explicit exception is raised here; runtime input errors are handled by curses.
        """

        #
        # EN:
        # This is the main interactive event loop.
        # The loop repeatedly:
        # - renders one frame
        # - waits for one key event
        # - updates viewer state
        # - lets the next iteration redraw from that new state
        #
        # RU:
        # Это основной interactive event loop.
        # Цикл многократно:
        # - рисует один кадр
        # - ждет одно событие клавиатуры
        # - обновляет состояние viewer
        # - на следующей итерации заново рисует сцену из нового состояния
        #
        curses.use_default_colors()
        if curses.has_colors():
            colors = [
                curses.COLOR_MAGENTA,
                curses.COLOR_CYAN,
                curses.COLOR_GREEN,
                curses.COLOR_YELLOW,
                curses.COLOR_RED,
                curses.COLOR_BLUE,
            ]
            for idx, color in enumerate(colors, start=1):
                curses.init_pair(idx, color, -1)

        stdscr.keypad(True)
        curses.cbreak()
        curses.noecho()

        while True:
            self.draw(stdscr)
            key = stdscr.get_wch()

            if key in ("q", "Q", "й", "Й"):
                break
            if key in (curses.KEY_UP, "k", "K", "л", "Л"):
                self.offset_y -= 1
                self.pending_fit = False
            elif key in (curses.KEY_DOWN, "j", "J", "о", "О"):
                self.offset_y += 1
                self.pending_fit = False
            elif key in (curses.KEY_LEFT, "h", "H", "р", "Р"):
                self.offset_x -= 4
                self.pending_fit = False
            elif key in (curses.KEY_RIGHT, "l", "L", "д", "Д"):
                self.offset_x += 4
                self.pending_fit = False
            elif key == curses.KEY_PPAGE:
                self.offset_y -= max(1, stdscr.getmaxyx()[0] - 4)
                self.pending_fit = False
            elif key == curses.KEY_NPAGE:
                self.offset_y += max(1, stdscr.getmaxyx()[0] - 4)
                self.pending_fit = False
            elif key in ("g", "п"):
                self.offset_y = 0
                self.pending_fit = False
            elif key in ("G", "П"):
                self.offset_y = 10**9
                self.pending_fit = False
            elif key in ("+", "="):
                self.zoom_in()
            elif key == "-":
                self.zoom_out()
            elif key in ("f", "F", "а", "А"):
                self.fit()
            elif key in ("m", "M", "ь", "Ь"):
                self.toggle_presentation()
            elif key in ("n", "N", "т", "Т"):
                self.step_presentation(1)
            elif key in ("p", "P", "з", "З"):
                self.step_presentation(-1)
            elif key in ("0", "\x1b"):
                self.reset_view_mode()
            elif key in ("2", "3", "4", "5"):
                if self.presentation_mode:
                    self.set_presentation_level(int(key))
                else:
                    self.toggle_fold_level(int(key))


def parse_file(path: Path) -> tuple[Node, str]:
    """Parse a supported file and return the root tree with its format.

    Args:
        path (Path): Input file path.

    Returns:
        tuple[Node, str]: Parsed root node and detected format.

    Raises:
        ValueError: If the file contents are not a supported mindmap format.
        OSError: If the file cannot be read.
    """

    text = path.read_text(encoding="utf-8")
    source_format = detect_format(path, text)
    if source_format == "markmap":
        return parse_markmap(text), source_format
    return parse_plantuml_mindmap(text), source_format


def dump_tree(viewer: MindmapViewer) -> int:
    """Print the current rendered scene as plain text and exit.

    Args:
        viewer (MindmapViewer): Viewer with parsed state.

    Returns:
        int: Process exit code `0`.
    """

    scene = viewer._build_scene()
    canvas = [[" " for _ in range(scene.width)] for _ in range(scene.height)]

    for (x, y), mask in scene.line_masks.items():
        if 0 <= y < scene.height and 0 <= x < scene.width:
            canvas[y][x] = MASK_TO_CHAR.get(mask, "┼")

    for x, y, text, _depth, _node_id in scene.texts:
        if not (0 <= y < scene.height):
            continue
        for offset, ch in enumerate(text):
            px = x + offset
            if 0 <= px < scene.width:
                canvas[y][px] = ch

    for row in canvas:
        sys.stdout.write("".join(row).rstrip() + "\n")
    return 0


def main() -> int:
    """Parse CLI arguments and start the TUI or dump mode.

    Args:
        None

    Returns:
        int: Process exit code.

    Raises:
        No exception is propagated intentionally; failures are converted to exit codes.
    """

    print(f"Mindmap viewer for Markmap and PlantUML mindmaps. Version {__VERSION__}")
    parser = argparse.ArgumentParser(
        description=(
            f"Mindmap viewer for Markmap and PlantUML mindmaps. Version {__VERSION__}. "
            "Default mode is interactive TUI; use --web for the browser viewer."
        )
    )
    parser.add_argument("file", type=Path, help="Path to .mm / .puml / .plant / .plunt file [TUI, web, dump]")
    parser.add_argument("--dump", action="store_true", help="Print the rendered tree once and exit [dump]")
    parser.add_argument("--web", action="store_true", help="Start the built-in HTTP server and browser viewer [web]")
    parser.add_argument(
        "--presentation",
        action="store_true",
        help="Start in hierarchical presentation mode with focus at level 2 [TUI, web]",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host/interface to bind (default: 127.0.0.1) [web]")
    parser.add_argument("--port", type=int, default=8000, help="TCP port to bind (default: 8000) [web]")
    parser.add_argument(
        "--max-text-width",
        type=int,
        default=28,
        help="Maximum width of non-root node text before wrapping (default: 28) [TUI, web]",
    )
    parser.add_argument(
        "--root-text-width",
        type=int,
        default=36,
        help="Maximum width of the central root topic before wrapping (default: 36) [TUI, web]",
    )
    parser.add_argument(
        "--layout",
        choices=("right", "both"),
        default="right",
        help="Layout mode: all branches right or split across both sides (default: right) [TUI; web always uses right]",
    )
    args = parser.parse_args()

    if not args.file.exists():
        print(f"File not found: {args.file}", file=sys.stderr)
        return 2

    try:
        root, source_format = parse_file(args.file)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.max_text_width < 4:
        print("Error: --max-text-width must be at least 4", file=sys.stderr)
        return 2
    if args.root_text_width < 4:
        print("Error: --root-text-width must be at least 4", file=sys.stderr)
        return 2
    if not (1 <= args.port <= 65535):
        print("Error: --port must be in the range 1..65535", file=sys.stderr)
        return 2

    viewer = MindmapViewer(
        root=root,
        file_path=args.file,
        source_format=source_format,
        max_text_width=args.max_text_width,
        root_text_width=args.root_text_width,
        layout_mode=args.layout,
    )
    if args.presentation:
        if viewer.presentation_branches:
            viewer.presentation_mode = True
            viewer.presentation_focus_level = 2
            viewer.presentation_branch_index = 0
            viewer.presentation_child_indices.clear()
            viewer._invalidate_presentation_cache()
            viewer.status_message = viewer._presentation_status_text()
            viewer.pending_fit = True
        else:
            viewer.status_message = "Presentation mode requires second-level branches"
    if args.dump:
        return dump_tree(viewer)
    if args.web:
        web_layout_mode = "right"
        if args.layout != "right":
            print("Warning: web mode currently supports only right layout; forcing --layout right", file=sys.stderr)
        try:
            source_text = args.file.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return run_web_server(
            file_path=args.file,
            source_text=source_text,
            root=root,
            source_format=source_format,
            max_text_width=args.max_text_width,
            root_text_width=args.root_text_width,
            layout_mode=web_layout_mode,
            start_presentation=args.presentation,
            host=args.host,
            port=args.port,
        )

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("TUI mode requires a real terminal. Use --dump for non-interactive output.", file=sys.stderr)
        return 1

    try:
        curses.wrapper(viewer.run)
    except KeyboardInterrupt:
        return 130
    except curses.error as exc:
        print(f"Curses error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
