/*
EN:
This file implements the browser-side mindmap viewer for the built-in web mode.
The Python process parses the source file and serves a normalized JSON tree.
Then this script converts that tree into markmap-compatible markdown, creates a
markmap instance, and keeps it synchronized with browser UI state such as fold
levels, presentation mode, zoom, and runtime settings.

RU:
Этот файл реализует browser-side viewer для встроенного web-режима.
Python-процесс разбирает исходный файл и отдает нормализованное JSON-дерево.
Затем этот скрипт преобразует дерево в markdown, совместимый с markmap,
создает экземпляр markmap и синхронизирует его с состоянием UI браузера:
уровнями сворачивания, presentation mode, zoom и runtime-настройками.
*/

/*
EN:
These variables hold the long-lived browser state for the current page.
- `markmapInstance`: active markmap renderer bound to the current SVG element.
- `sourceTreeData`: normalized tree payload received from Python before any markdown conversion.
- `sourceRoot`: original parsed tree after conversion to markmap format.
- `currentRoot`: current visible tree after fold/presentation transformations.
- `currentFoldLevel`: requested visible depth, or `null` when fully expanded.
- `presentationMode`: whether hierarchical presentation mode is active.
- `presentationBranchIndex`: index of the active level-2 branch.
- `presentationFocusLevel`: current focus depth inside presentation mode.
- `presentationChildIndices`: selected child indices for deeper presentation levels.
- `renderVersion`: monotonically increasing token used to discard stale async renders.
- `currentOptions`: markmap runtime options controlled by the settings panel.
- `browserWrapWidth`: browser-side wrap width for non-root nodes in characters.

RU:
Эти переменные содержат долгоживущее состояние страницы.
- `markmapInstance`: активный renderer markmap, привязанный к текущему SVG.
- `sourceTreeData`: нормализованное дерево из Python до преобразования в markdown.
- `sourceRoot`: исходное распарсенное дерево после преобразования в формат markmap.
- `currentRoot`: текущее отображаемое дерево после fold/presentation-преобразований.
- `currentFoldLevel`: запрошенная видимая глубина или `null`, если все раскрыто.
- `presentationMode`: включен ли иерархический presentation mode.
- `presentationBranchIndex`: индекс активной ветки второго уровня.
- `presentationFocusLevel`: текущая глубина фокуса в presentation mode.
- `presentationChildIndices`: выбранные индексы дочерних узлов для более глубоких presentation-level.
- `renderVersion`: возрастающий токен для отбрасывания устаревших async-рендеров.
- `currentOptions`: runtime-настройки markmap, управляемые через settings panel.
- `browserWrapWidth`: browser-side ширина переноса для некорневых узлов в символах.
*/
let markmapInstance = null;
let sourceTreeData = null;
let sourceRoot = null;
let currentRoot = null;
let currentFoldLevel = null;
let presentationMode = false;
let presentationBranchIndex = 0;
let presentationFocusLevel = 2;
let presentationChildIndices = {};
let renderVersion = 0;
let baseMaxTextWidth = 28;
let baseRootTextWidth = 36;
let browserWrapWidth = 28;
let currentOptions = {
    duration: 0,
    maxWidth: 0,
    paddingX: 8,
    nodeMinHeight: 20,
    spacingVertical: 10,
    spacingHorizontal: 70,
    autoFit: false,
    embedGlobalCSS: true,
};

const defaultOptions = { ...currentOptions };
let defaultBrowserWrapWidth = 28;

/*
EN:
Normalize text coming from Python or intermediate tree transformations.
The viewer wants one consistent representation for line breaks before building
markdown for markmap, so it converts `<br>` and all newline variants into `\n`.

RU:
Нормализует текст, приходящий из Python или из промежуточных преобразований дерева.
Viewer хочет иметь одно согласованное представление переносов строк перед
построением markdown для markmap, поэтому преобразует `<br>` и все варианты
перевода строки в `\n`.
*/
function normalizeNodeText(text) {
    return String(text || "")
        .replace(/<br\s*\/?>/gi, "\n")
        .replace(/\r\n/g, "\n")
        .replace(/\r/g, "\n");
}

/*
EN:
Wrap one logical paragraph into multiple lines with a character-width limit.
This function is intentionally simple and deterministic: it does not depend on
browser font metrics, so root wrapping behaves predictably for both `.mm` and
PlantUML sources.

RU:
Разбивает один логический абзац на несколько строк с ограничением по ширине
в символах. Функция намеренно простая и детерминированная: она не зависит от
метрик шрифта браузера, поэтому перенос корневой темы ведет себя предсказуемо
и для `.mm`, и для PlantUML-источников.
*/
function wrapParagraph(paragraph, width) {
    if (!paragraph) {
        return [""];
    }

    const words = paragraph.trim().split(/\s+/).filter(Boolean);
    if (!words.length) {
        return [""];
    }

    const lines = [];
    let current = "";

    for (const word of words) {
        if (!current) {
            if (word.length <= width) {
                current = word;
            } else {
                for (let index = 0; index < word.length; index += width) {
                    lines.push(word.slice(index, index + width));
                }
            }
            continue;
        }

        const candidate = `${current} ${word}`;
        if (candidate.length <= width) {
            current = candidate;
            continue;
        }

        lines.push(current);
        if (word.length <= width) {
            current = word;
        } else {
            current = "";
            for (let index = 0; index < word.length; index += width) {
                lines.push(word.slice(index, index + width));
            }
        }
    }

    if (current) {
        lines.push(current);
    }

    return lines.length ? lines : [""];
}

/*
EN:
Apply root-specific wrapping rules. The root topic uses `root_text_width`,
which is separate from the general node width. This mirrors the TUI behavior,
where the central topic is treated differently from regular nodes.

RU:
Применяет специальные правила переноса для корневой темы. Корневой узел
использует `root_text_width`, который отделен от общей ширины обычных узлов.
Это повторяет поведение TUI, где центральная тема обрабатывается иначе, чем
остальные элементы дерева.
*/
function wrapTextWithBreaks(text, width) {
    const paragraphs = normalizeNodeText(text).split("\n");
    const lines = [];

    for (const paragraph of paragraphs) {
        if (!paragraph) {
            lines.push("");
            continue;
        }
        lines.push(...wrapParagraph(paragraph, Math.max(4, width)));
    }

    return lines.join("<br>");
}

/*
EN:
Prepare node content for markdown generation.
- Root node: wrap using the dedicated root width.
- Non-root nodes: wrap using the general non-root width.

RU:
Подготавливает содержимое узла для генерации markdown.
- Корневой узел: переносится с использованием отдельной ширины root.
- Некорневые узлы: переносятся с использованием общей ширины обычных узлов.
*/
function formatNodeContent(text, depth, rootTextWidth, maxTextWidth) {
    const normalized = normalizeNodeText(text);
    const width = depth === 0 ? rootTextWidth : maxTextWidth;
    return wrapTextWithBreaks(normalized, width);
}

/*
EN:
Escape ordered-list prefixes like `1. text` so that markmap does not interpret
node text as markdown list syntax inside a bullet node.

RU:
Экранирует префиксы вида `1. text`, чтобы markmap не интерпретировал текст
узла как markdown-список внутри bullet-элемента.
*/
function escapeOrderedListPrefix(text) {
    return text.replace(/^(\d+)\.\s+/g, "$1\\. ");
}

/*
EN:
Convert the normalized JSON tree from Python into markmap-compatible markdown.
This keeps Python as the single source of truth for parsing and tree shape,
while the browser reuses markmap only for graphical rendering and interaction.

RU:
Преобразует нормализованное JSON-дерево из Python в markdown, совместимый с
markmap. Так Python остается единственным источником истины для парсинга и
структуры дерева, а браузер использует markmap только для графического
рендеринга и интерактива.
*/
function treeToMarkmapMarkdown(node, depth = 0, rootTextWidth = 36, maxTextWidth = 28) {
    if (!node) {
        return "";
    }

    const indent = "  ".repeat(depth);
    const content = escapeOrderedListPrefix(formatNodeContent(node.content, depth, rootTextWidth, maxTextWidth));
    const lines = [`${indent}- ${content}`];

    for (const child of node.children || []) {
        lines.push(treeToMarkmapMarkdown(child, depth + 1, rootTextWidth, maxTextWidth));
    }

    return lines.join("\n");
}

/*
EN:
Build the final markmap document for the web renderer.
The current browser mode always uses a right-growing markmap layout, so this
function only applies the text-wrapping rules coming from Python.

RU:
Строит итоговый документ для web-renderer-а markmap.
Текущий browser mode всегда использует праворастущий layout markmap, поэтому
эта функция применяет только правила переноса текста, приходящие из Python.
*/
function buildMarkmapDocument(node, rootTextWidth, maxTextWidth) {
    return treeToMarkmapMarkdown(node, 0, rootTextWidth, maxTextWidth);
}

/*
EN:
Resolve the effective text wrapping widths for the current browser state.
The browser-side slider controls only non-root nodes. The root topic always
keeps the dedicated `root_text_width` value that came from Python so the
central theme remains stable while the user tunes other nodes.

RU:
Определяет эффективные ширины переноса текста для текущего состояния браузера.
Browser-side слайдер управляет только некорневыми узлами. Корневая тема всегда
сохраняет отдельное значение `root_text_width`, пришедшее из Python, чтобы
центральная тема оставалась стабильной при настройке остальных узлов.
*/
function getEffectiveTextWidths() {
    return {
        maxTextWidth: Math.max(4, browserWrapWidth),
        rootTextWidth: baseRootTextWidth,
    };
}

/*
EN:
Rebuild the markmap source tree from the original Python payload and the
current wrapping widths. This keeps wrapping deterministic and avoids mixing
explicit CLI line breaks with markmap's pixel-based width heuristics.

RU:
Пересобирает исходное дерево markmap из оригинального payload от Python и
текущих ширин переноса. Это делает wrapping детерминированным и не смешивает
явные CLI-переносы со второй эвристикой markmap на основе пикселей.
*/
function rebuildSourceRoot() {
    if (!sourceTreeData) {
        sourceRoot = null;
        return;
    }

    const { rootTextWidth, maxTextWidth } = getEffectiveTextWidths();
    const markmapContent = buildMarkmapDocument(sourceTreeData, rootTextWidth, maxTextWidth);
    if (!markmapContent) {
        sourceRoot = null;
        return;
    }

    const { Transformer } = window.markmap;
    const transformer = new Transformer();
    const { root } = transformer.transform(markmapContent);
    sourceRoot = assignColors(root);
}

/*
EN:
Assign deterministic colors by depth so the same branch level always receives
the same palette slot after re-rendering. This avoids visual jumps when the map
is rebuilt after fold or presentation state changes.

RU:
Назначает детерминированные цвета по глубине, чтобы один и тот же уровень
веток всегда получал одинаковый цвет после перерисовки. Это уменьшает
визуальные скачки, когда карта перестраивается после fold или изменения
presentation mode.
*/
function assignColors(node, depth = 0) {
    const colors = ["#5E35B1", "#1E88E5", "#43A047", "#FB8C00", "#E53935", "#8E24AA", "#00ACC1"];
    if (!node.payload) {
        node.payload = {};
    }
    node.payload.color = colors[depth % colors.length];
    if (node.children && node.children.length > 0) {
        node.children.forEach((child) => assignColors(child, depth + 1));
    }
    return node;
}

/*
EN:
Deep-clone the tree before mutating fold flags. The original tree is preserved
so we can always rebuild the visible representation from a clean source state.

RU:
Глубоко клонирует дерево перед изменением флагов fold. Исходное дерево
сохраняется неизменным, поэтому видимое представление всегда можно пересобрать
из чистого source state.
*/
function cloneNode(node) {
    if (!node) {
        return null;
    }

    return {
        ...node,
        payload: node.payload ? { ...node.payload } : undefined,
        state: node.state ? { ...node.state } : undefined,
        children: (node.children || []).map(cloneNode),
    };
}

/*
EN:
Remove all markmap fold markers from the cloned tree. This is the first step of
every re-render so the next view is derived only from the current UI state.

RU:
Удаляет все маркеры fold из клонированного дерева. Это первый шаг каждой
перерисовки, чтобы следующий вид выводился только из текущего состояния UI.
*/
function clearFoldFlags(node) {
    if (!node) {
        return node;
    }

    if (node.payload && node.payload.fold) {
        delete node.payload.fold;
    }

    if (node.children && node.children.length > 0) {
        node.children.forEach(clearFoldFlags);
    }

    return node;
}

/*
EN:
Collapse all descendants starting from the requested depth. In markmap terms,
this means setting `payload.fold = 1` on nodes whose children must become
hidden until the user expands or resets the map.

RU:
Сворачивает все потомки, начиная с запрошенной глубины. В терминах markmap
это означает установку `payload.fold = 1` для узлов, чьи дочерние элементы
должны быть скрыты, пока пользователь не раскроет карту или не выполнит reset.
*/
function applyFoldLevel(node, foldLevel, depth = 1) {
    if (!node) {
        return node;
    }

    if (!node.payload) {
        node.payload = {};
    }

    if (node.children && node.children.length > 0 && foldLevel && depth >= foldLevel) {
        node.payload.fold = 1;
    } else if (node.payload.fold) {
        delete node.payload.fold;
    }

    if (node.children && node.children.length > 0) {
        node.children.forEach((child) => applyFoldLevel(child, foldLevel, depth + 1));
    }

    return node;
}

/*
EN:
Return every candidate index-path for one presentation level.
Paths are expressed as child indices starting from the root children, so they
remain stable even when the markmap tree is rebuilt from scratch.

RU:
Возвращает все candidate index-path для одного presentation-level.
Путь задается индексами дочерних узлов начиная от детей корня, поэтому он
остается стабильным даже если дерево markmap полностью пересобирается.
*/
function getPresentationCandidatePaths(root, targetLevel = presentationFocusLevel) {
    const paths = [];

    function walk(node, depth, indexPath) {
        if (depth === targetLevel) {
            paths.push(indexPath);
            return;
        }

        (node.children || []).forEach((child, childIndex) => {
            walk(child, depth + 1, [...indexPath, childIndex]);
        });
    }

    walk(root, 1, []);
    return paths;
}

function pathKey(indexPath) {
    return indexPath.join("/");
}

function getCurrentPresentationIndexPath(root, targetLevel = presentationFocusLevel) {
    if (!root) {
        return [];
    }

    const branches = root.children || [];
    if (!branches.length || targetLevel < 2) {
        return [];
    }

    presentationBranchIndex = ((presentationBranchIndex % branches.length) + branches.length) % branches.length;
    const indexPath = [presentationBranchIndex];
    let current = branches[presentationBranchIndex];

    for (let level = 3; level <= targetLevel; level += 1) {
        const children = current.children || [];
        if (!children.length) {
            break;
        }
        const currentIndex = ((presentationChildIndices[level] || 0) % children.length + children.length) % children.length;
        presentationChildIndices[level] = currentIndex;
        indexPath.push(currentIndex);
        current = children[currentIndex];
    }

    return indexPath;
}

function applyPresentationIndexPath(indexPath) {
    if (!indexPath.length) {
        return;
    }

    presentationBranchIndex = indexPath[0];
    presentationChildIndices = {};
    indexPath.slice(1).forEach((childIndex, index) => {
        presentationChildIndices[index + 3] = childIndex;
    });
}

function getPresentationNodeByPath(root, indexPath) {
    if (!root) {
        return null;
    }

    let current = root;
    for (const childIndex of indexPath) {
        const children = current.children || [];
        if (!children[childIndex]) {
            return null;
        }
        current = children[childIndex];
    }

    return current;
}

function getPresentationPathNodes(root) {
    if (!root) {
        return [];
    }

    const indexPath = getCurrentPresentationIndexPath(root);
    const pathNodes = [root];
    let current = root;

    for (const childIndex of indexPath) {
        const children = current.children || [];
        if (!children[childIndex]) {
            break;
        }
        current = children[childIndex];
        pathNodes.push(current);
    }

    return pathNodes;
}

function getActivePresentationNode(root, level = presentationFocusLevel) {
    return getPresentationNodeByPath(root, getCurrentPresentationIndexPath(root, level));
}

function collectPresentationSubtree(node, bucket) {
    if (!node) {
        return;
    }

    bucket.add(node);
    (node.children || []).forEach((child) => collectPresentationSubtree(child, bucket));
}

/*
EN:
Hierarchical presentation mode keeps visible:
- the full ancestor path to the active node
- the complete subtree of that active node
Everything outside that area is folded at the highest possible point.

RU:
Иерархический presentation mode оставляет видимыми:
- полный путь предков до активного узла
- полное поддерево этого активного узла
Все, что находится вне этой области, сворачивается в максимально верхней точке.
*/
function applyPresentationMode(root) {
    const pathNodes = getPresentationPathNodes(root);
    const activeNode = getActivePresentationNode(root);
    if (!pathNodes.length || !activeNode) {
        return root;
    }

    const allowedNodes = new Set(pathNodes);
    collectPresentationSubtree(activeNode, allowedNodes);

    function walk(node) {
        if (!node || !(node.children || []).length) {
            return;
        }

        if (!node.payload) {
            node.payload = {};
        }

        if (!allowedNodes.has(node)) {
            node.payload.fold = 1;
            return;
        }

        delete node.payload.fold;
        (node.children || []).forEach(walk);
    }

    walk(root);

    return root;
}

/*
EN:
Apply post-render visual emphasis for presentation mode.
Text and connector lines on the active presentation path and in the active
subtree stay fully opaque, while the remaining text and lines become softer.
This mirrors the TUI behavior more closely.

RU:
Применяет post-render визуальное выделение для presentation mode.
Текст и линии активного presentation-path и активного поддерева остаются
полностью яркими, а остальной текст и линии становятся более бледными.
Это ближе к поведению TUI.
*/
function applyPresentationStyling() {
    if (!markmapInstance || !currentRoot) {
        return;
    }

    const svg = document.getElementById("markmap-svg");
    if (!svg) {
        return;
    }

    const activeNode = presentationMode ? getActivePresentationNode(currentRoot) : null;
    const activeNodes = new Set();
    const activePaths = new Set();

    if (presentationMode && activeNode) {
        getPresentationPathNodes(currentRoot).forEach((node) => activeNodes.add(node));
        collectPresentationSubtree(activeNode, activeNodes);
        activeNodes.forEach((node) => {
            if (node?.state?.path) {
                activePaths.add(node.state.path);
            }
        });
    }

    svg.querySelectorAll("path.markmap-link").forEach((element) => {
        const nodePath = element.getAttribute("data-path");
        const shouldDimLine = Boolean(
            presentationMode
            && activeNode
            && nodePath
            && !activePaths.has(nodePath)
        );
        const lineOpacity = shouldDimLine ? "0.22" : "1";
        element.style.opacity = lineOpacity;
        element.style.strokeOpacity = lineOpacity;
    });

    svg.querySelectorAll("g.markmap-node").forEach((group) => {
        const nodePath = group.getAttribute("data-path");
        const shouldDimText = Boolean(
            presentationMode
            && activeNode
            && nodePath
            && !activePaths.has(nodePath)
        );

        const foreignObject = group.querySelector("foreignObject");
        const foreignContent = foreignObject?.querySelector("div");
        const line = group.querySelector("line");
        const circle = group.querySelector("circle");

        if (foreignObject) {
            foreignObject.style.opacity = shouldDimText ? "0.42" : "1";
        }
        if (foreignContent) {
            foreignContent.style.opacity = shouldDimText ? "0.42" : "1";
        }
        if (line) {
            const lineOpacity = shouldDimText ? "0.22" : "1";
            line.style.opacity = lineOpacity;
            line.style.strokeOpacity = lineOpacity;
        }
        if (circle) {
            const circleOpacity = shouldDimText ? "0.22" : "1";
            circle.style.opacity = circleOpacity;
            circle.style.strokeOpacity = circleOpacity;
            circle.style.fillOpacity = circleOpacity;
        }
    });
}

/*
EN:
Build the actual tree that should be shown right now.
Pipeline:
1. clone source tree
2. clear old fold markers
3. apply presentation mode if enabled
4. otherwise apply fold level if one is selected

RU:
Строит фактическое дерево, которое должно отображаться прямо сейчас.
Пайплайн:
1. клонировать исходное дерево
2. убрать старые fold-маркеры
3. применить presentation mode, если он включен
4. иначе применить выбранный уровень сворачивания
*/
function buildRenderedRoot() {
    const clonedRoot = cloneNode(sourceRoot);
    if (!clonedRoot) {
        return null;
    }

    clearFoldFlags(clonedRoot);
    if (presentationMode) {
        return applyPresentationMode(clonedRoot);
    }
    if (!currentFoldLevel) {
        return clonedRoot;
    }

    return applyFoldLevel(clonedRoot, currentFoldLevel);
}

/*
EN:
Refresh the top toolbar message describing current fold state.
The wording intentionally matches the available keyboard shortcuts.

RU:
Обновляет сообщение в верхнем toolbar, описывающее текущее состояние fold.
Формулировка специально соответствует доступным горячим клавишам.
*/
function updateFoldStatus() {
    const status = document.getElementById("fold-status");
    if (!status) {
        return;
    }

    if (presentationMode) {
        status.textContent = `Presentation mode at level ${presentationFocusLevel}. Keys 2-5 change focus depth, N/P move across that level`;
    } else if (currentFoldLevel === null) {
        status.textContent = "All levels are expanded. Keys: 2-5 set visible depth, 0 expands all";
    } else if (currentFoldLevel <= 1) {
        status.textContent = "Only the root level is visible. Press 2-5 to open deeper levels, 0 to expand all";
    } else {
        status.textContent = `Visible up to level ${currentFoldLevel}. Press ${currentFoldLevel} to close it, 0 to expand all`;
    }
}

/*
EN:
Refresh the top toolbar message describing current presentation state and keep
the button label synchronized with it.

RU:
Обновляет сообщение в верхнем toolbar о состоянии presentation mode и
синхронизирует с ним подпись кнопки.
*/
function updatePresentationStatus() {
    const status = document.getElementById("presentation-status");
    const button = document.getElementById("presentation-toggle");
    if (!status || !button) {
        return;
    }

    if (!presentationMode) {
        status.textContent = "Presentation mode off. Press M to enable it, then use 2-5 and N/P";
        button.textContent = "Presentation";
        return;
    }

    const candidatePaths = getPresentationCandidatePaths(sourceRoot);
    const currentPath = pathKey(getCurrentPresentationIndexPath(sourceRoot));
    const currentIndex = Math.max(0, candidatePaths.findIndex((item) => pathKey(item) === currentPath));
    const activeNode = getActivePresentationNode(sourceRoot);
    if (!candidatePaths.length || !activeNode) {
        status.textContent = `Presentation mode on, but there are no level-${presentationFocusLevel} nodes`;
        button.textContent = "Exit Presentation";
        return;
    }

    const branchTitle = activeNode.content || `Node ${currentIndex + 1}`;
    status.textContent = `Presentation L${presentationFocusLevel}: ${currentIndex + 1}/${candidatePaths.length} - ${branchTitle}. Keys: N next, P previous`;
    button.textContent = "Exit Presentation";
}

/*
EN:
Read the current SVG transform from the markmap root `<g>` element.
This allows the viewer to preserve the user's pan/zoom position across
re-renders triggered by settings, folding, or presentation updates.

RU:
Считывает текущий SVG-transform из корневого элемента `<g>` markmap.
Это позволяет сохранять пользовательское положение pan/zoom между
перерисовками, вызванными настройками, folding или presentation updates.
*/
function getCurrentTransform() {
    if (!markmapInstance) {
        return null;
    }

    try {
        const svg = document.getElementById("markmap-svg");
        if (!svg) {
            return null;
        }

        const g = svg.querySelector("g");
        if (!g) {
            return null;
        }

        const transform = g.getAttribute("transform");
        if (!transform) {
            return null;
        }

        const match = transform.match(/translate\(([^,]+),([^)]+)\)\s*scale\(([^)]+)\)/);
        if (!match) {
            return null;
        }

        return {
            x: parseFloat(match[1]),
            y: parseFloat(match[2]),
            scale: parseFloat(match[3]),
        };
    } catch (error) {
        console.error("Error getting transform:", error);
        return null;
    }
}

/*
EN:
Apply a previously captured transform back to the markmap `<g>` element and
also mirror it into markmap internal state when available.

RU:
Применяет ранее сохраненный transform обратно к элементу `<g>` markmap и,
если возможно, дублирует его во внутреннее состояние markmap.
*/
function applyTransform(transform) {
    if (!transform || !markmapInstance) {
        return;
    }

    try {
        const svg = document.getElementById("markmap-svg");
        if (!svg) {
            return;
        }

        const g = svg.querySelector("g");
        if (!g) {
            return;
        }

        g.setAttribute("transform", `translate(${transform.x},${transform.y}) scale(${transform.scale})`);

        if (markmapInstance.state) {
            markmapInstance.state.data = {
                ...markmapInstance.state.data,
                x: transform.x,
                y: transform.y,
                scale: transform.scale,
            };
        }
    } catch (error) {
        console.error("Error applying transform:", error);
    }
}

/*
EN:
Wait for two animation frames. One frame is often not enough after a markmap
rebuild because layout and DOM geometry may still be settling.

RU:
Ждет два animation frame. Одного кадра часто недостаточно после rebuild в
markmap, потому что layout и геометрия DOM еще могут не успеть стабилизироваться.
*/
function waitForNextFrame() {
    return new Promise((resolve) => {
        requestAnimationFrame(() => {
            requestAnimationFrame(resolve);
        });
    });
}

/*
EN:
In presentation mode the active focus node should stay visually centered vertically.
This helper locates the corresponding SVG group and adjusts the transform after
rendering so the focused node is easier to present.

RU:
В presentation mode активный фокусный узел должен оставаться вертикально по центру.
Этот helper находит соответствующую SVG-группу и после рендеринга корректирует
transform так, чтобы фокусный узел было удобнее показывать.
*/
function centerPresentationBranchVertically() {
    if (!presentationMode || !markmapInstance || !currentRoot) {
        return;
    }

    const activeNode = getActivePresentationNode(currentRoot);
    if (!activeNode || typeof markmapInstance.findElement !== "function") {
        return;
    }

    try {
        const svg = document.getElementById("markmap-svg");
        if (!svg) {
            return;
        }

        const elementInfo = markmapInstance.findElement(activeNode);
        if (!elementInfo?.g) {
            return;
        }

        const currentTransform = getCurrentTransform();
        if (!currentTransform) {
            return;
        }

        const svgRect = svg.getBoundingClientRect();
        const branchRect = elementInfo.g.getBoundingClientRect();
        if (!svgRect.height || !branchRect.height) {
            return;
        }

        const svgCenterY = svgRect.top + (svgRect.height / 2);
        const branchCenterY = branchRect.top + (branchRect.height / 2);
        const deltaY = svgCenterY - branchCenterY;

        if (Math.abs(deltaY) < 1) {
            return;
        }

        applyTransform({
            ...currentTransform,
            y: currentTransform.y + deltaY,
        });
    } catch (error) {
        console.error("Error centering presentation node:", error);
    }
}

/*
EN:
Rebuild the markmap view from the current browser state.
Important details:
- every render uses a fresh tree derived from `sourceRoot`
- transform is preserved when possible
- `renderVersion` protects against late async completion of older renders

RU:
Полностью перестраивает markmap-представление из текущего browser state.
Важные детали:
- каждый рендер использует свежее дерево, полученное из `sourceRoot`
- transform сохраняется, когда это возможно
- `renderVersion` защищает от позднего завершения старых async-рендеров
*/
async function updateMarkmap() {
    rebuildSourceRoot();
    currentRoot = buildRenderedRoot();
    if (!currentRoot) {
        return;
    }

    const svg = document.getElementById("markmap-svg");
    if (!svg) {
        return;
    }

    const savedTransform = getCurrentTransform();
    const currentRenderToken = ++renderVersion;
    svg.innerHTML = "";

    const { Markmap } = window.markmap;
    markmapInstance = Markmap.create(svg, {
        ...currentOptions,
        color: (node) => node.payload?.color || "#5E35B1",
    });

    await Promise.resolve(markmapInstance.setData(currentRoot));
    if (currentRenderToken !== renderVersion) {
        return;
    }

    updateFoldStatus();
    updatePresentationStatus();
    applyPresentationStyling();

    if (savedTransform) {
        applyTransform(savedTransform);
    } else {
        markmapInstance.fit();
    }

    await waitForNextFrame();
    if (currentRenderToken !== renderVersion) {
        return;
    }

    centerPresentationBranchVertically();
    applyPresentationStyling();
}

/*
EN:
Wire the settings panel to markmap runtime options.
Each slider changes one option and immediately triggers a re-render so the user
can tune the diagram interactively without reloading the page.

RU:
Подключает settings panel к runtime-настройкам markmap.
Каждый слайдер изменяет один параметр и сразу инициирует перерисовку, чтобы
пользователь мог интерактивно настраивать диаграмму без перезагрузки страницы.
*/
function initializeSettings() {
    document.getElementById("settings-toggle").onclick = () => {
        document.getElementById("settings-panel").classList.toggle("active");
    };

    document.getElementById("close-settings").onclick = () => {
        document.getElementById("settings-panel").classList.remove("active");
    };

    document.getElementById("presentation-toggle").onclick = () => {
        togglePresentationMode();
    };

    const sliders = [
        { id: "duration", key: "duration" },
        { id: "nodeMinHeight", key: "nodeMinHeight" },
        { id: "spacingVertical", key: "spacingVertical" },
        { id: "spacingHorizontal", key: "spacingHorizontal" },
    ];

    const wrapWidthSlider = document.getElementById("wrapWidth-slider");
    const wrapWidthValue = document.getElementById("wrapWidth-value");

    sliders.forEach(({ id, key }) => {
        const slider = document.getElementById(`${id}-slider`);
        const value = document.getElementById(`${id}-value`);

        slider.oninput = () => {
            value.textContent = slider.value;
            currentOptions[key] = parseInt(slider.value, 10);
            updateMarkmap();
        };
    });

    wrapWidthSlider.oninput = () => {
        wrapWidthValue.textContent = wrapWidthSlider.value;
        browserWrapWidth = parseInt(wrapWidthSlider.value, 10);
        updateMarkmap();
    };

    document.getElementById("reset-settings").onclick = () => {
        const savedTransform = getCurrentTransform();
        currentOptions = { ...defaultOptions };
        browserWrapWidth = defaultBrowserWrapWidth;

        sliders.forEach(({ id, key }) => {
            const slider = document.getElementById(`${id}-slider`);
            const value = document.getElementById(`${id}-value`);
            slider.value = defaultOptions[key];
            value.textContent = defaultOptions[key];
        });

        wrapWidthSlider.value = defaultBrowserWrapWidth;
        wrapWidthValue.textContent = defaultBrowserWrapWidth;

        updateMarkmap();

        if (savedTransform) {
            setTimeout(() => {
                applyTransform(savedTransform);
            }, 10);
        }
    };
}

/*
EN:
Synchronize the settings panel with the current runtime options. This is used
after runtime defaults are applied so the panel reflects the actual startup
state instead of the hardcoded HTML slider values.

RU:
Синхронизирует settings panel с текущими runtime-настройками. Используется
после применения runtime-значений, чтобы панель показывала реальное стартовое
состояние, а не только жестко заданные значения из HTML.
*/
function syncSettingsControls() {
    const sliders = [
        { id: "duration", key: "duration" },
        { id: "nodeMinHeight", key: "nodeMinHeight" },
        { id: "spacingVertical", key: "spacingVertical" },
        { id: "spacingHorizontal", key: "spacingHorizontal" },
    ];

    sliders.forEach(({ id, key }) => {
        const slider = document.getElementById(`${id}-slider`);
        const value = document.getElementById(`${id}-value`);
        if (!slider || !value) {
            return;
        }

        slider.value = currentOptions[key];
        value.textContent = currentOptions[key];
    });

    const wrapWidthSlider = document.getElementById("wrapWidth-slider");
    const wrapWidthValue = document.getElementById("wrapWidth-value");
    if (wrapWidthSlider && wrapWidthValue) {
        wrapWidthSlider.value = browserWrapWidth;
        wrapWidthValue.textContent = browserWrapWidth;
    }
}

/*
EN:
Toggle presentation mode on or off. When enabled, the first second-level branch
becomes active by default to provide a deterministic starting point.

RU:
Включает или выключает presentation mode. При включении первой активной веткой
по умолчанию становится первая ветка второго уровня, чтобы старт был
детерминированным.
*/
function togglePresentationMode() {
    if (!sourceRoot) {
        return;
    }

    presentationMode = !presentationMode;
    if (presentationMode) {
        presentationFocusLevel = 2;
        presentationBranchIndex = 0;
        presentationChildIndices = {};
    }

    updateMarkmap();
}

/*
EN:
Change the active focus depth inside hierarchical presentation mode.
If the current path does not reach that depth, the request is rejected and the
viewer keeps the previous focus level.

RU:
Меняет активную глубину фокуса в иерархическом presentation mode.
Если текущий путь не достигает этой глубины, запрос отклоняется и viewer
оставляет предыдущий presentation-level.
*/
function setPresentationLevel(level) {
    if (!presentationMode || !sourceRoot) {
        return;
    }

    const previousLevel = presentationFocusLevel;
    presentationFocusLevel = level;
    const activeNode = getActivePresentationNode(sourceRoot);
    const currentPath = getCurrentPresentationIndexPath(sourceRoot);
    if (!activeNode || currentPath.length < level - 1) {
        presentationFocusLevel = previousLevel;
        updatePresentationStatus();
        return;
    }

    updateMarkmap();
}

/*
EN:
Move the presentation focus to the next or previous node of the currently
selected presentation level. The traversal is global for that level, so
crossing a parent boundary moves into the next section instead of looping
inside the current parent only.

RU:
Перемещает фокус presentation mode к следующему или предыдущему узлу текущего
presentation-level. Обход глобален для выбранной глубины, поэтому переход
через границу родителя ведет в следующий раздел, а не зацикливается внутри
одного родителя.
*/
function stepPresentationBranch(direction) {
    if (!presentationMode || !sourceRoot) {
        return;
    }

    const candidatePaths = getPresentationCandidatePaths(sourceRoot);
    if (!candidatePaths.length) {
        return;
    }

    const currentPath = pathKey(getCurrentPresentationIndexPath(sourceRoot));
    const currentIndex = candidatePaths.findIndex((item) => pathKey(item) === currentPath);
    const baseIndex = currentIndex >= 0 ? currentIndex : 0;
    const newIndex = (baseIndex + direction + candidatePaths.length) % candidatePaths.length;
    applyPresentationIndexPath(candidatePaths[newIndex]);
    updateMarkmap();
}

/*
EN:
Toggle visible depth similarly to the TUI behavior:
- first press sets the requested level
- pressing the same or a smaller level closes one layer
- entering fold mode automatically exits presentation mode

RU:
Переключает видимую глубину так же, как в TUI:
- первое нажатие задает нужный уровень
- повторное нажатие того же или меньшего уровня закрывает один слой
- вход в fold mode автоматически выключает presentation mode
*/
function toggleFoldLevel(level) {
    if (!sourceRoot) {
        return;
    }

    if (presentationMode) {
        presentationMode = false;
        presentationFocusLevel = 2;
        presentationChildIndices = {};
    }

    if (currentFoldLevel === null) {
        currentFoldLevel = level;
    } else if (currentFoldLevel >= level) {
        currentFoldLevel = level - 1;
    } else {
        currentFoldLevel = level;
    }

    updateMarkmap();
}

/*
EN:
Register keyboard shortcuts for fold and presentation mode. The logic mirrors
the terminal frontend so users can switch between TUI and web with the same
muscle memory.

RU:
Регистрирует горячие клавиши для fold и presentation mode. Логика повторяет
terminal frontend, чтобы пользователь мог переключаться между TUI и web с
одинаковой привычкой управления.
*/
function initializeKeyboardShortcuts() {
    document.addEventListener("keydown", (event) => {
        if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) {
            return;
        }

        const target = event.target;
        if (target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))) {
            return;
        }

        if (["2", "3", "4", "5"].includes(event.key)) {
            event.preventDefault();
            if (presentationMode) {
                setPresentationLevel(Number(event.key));
            } else {
                toggleFoldLevel(Number(event.key));
            }
            return;
        }

        if (event.key === "0" || event.key === "Escape") {
            if (!currentFoldLevel && !presentationMode) {
                return;
            }
            event.preventDefault();
            currentFoldLevel = null;
            presentationMode = false;
            presentationFocusLevel = 2;
            presentationBranchIndex = 0;
            presentationChildIndices = {};
            updateMarkmap();
            return;
        }

        if (event.key === "n" || event.key === "N" || event.key === "т" || event.key === "Т") {
            if (!presentationMode) {
                return;
            }
            event.preventDefault();
            stepPresentationBranch(1);
            return;
        }

        if (event.key === "p" || event.key === "P" || event.key === "з" || event.key === "З") {
            if (!presentationMode) {
                return;
            }
            event.preventDefault();
            stepPresentationBranch(-1);
            return;
        }

        if (event.key === "m" || event.key === "M" || event.key === "ь" || event.key === "Ь") {
            event.preventDefault();
            togglePresentationMode();
        }
    });
}

/*
EN:
Fetch the normalized JSON tree from the Python backend.
The browser does not parse `.mm` or PlantUML directly anymore; Python has
already resolved the source into one consistent tree model.

RU:
Получает нормализованное JSON-дерево от Python backend-а.
Браузер больше не разбирает `.mm` или PlantUML напрямую; Python уже привел
исходник к одной согласованной модели дерева.
*/
async function loadPayload() {
    const treeResponse = await fetch("/api/tree", { cache: "no-store" });

    if (!treeResponse.ok) {
        throw new Error(`Failed to load tree payload: HTTP ${treeResponse.status}`);
    }
    return await treeResponse.json();
}

/*
EN:
Main page bootstrap:
1. load metadata and the parsed tree from Python
2. convert the tree to markmap markdown
3. create SVG container
4. initialize markmap
5. apply initial fold/presentation state
6. bind toolbar actions and settings panel

RU:
Основная инициализация страницы:
1. загрузить метаданные и распарсенное дерево из Python
2. преобразовать дерево в markdown для markmap
3. создать SVG-контейнер
4. инициализировать markmap
5. применить начальное состояние fold/presentation
6. подключить toolbar и settings panel
*/
async function loadViewer() {
    try {
        const meta = await loadPayload();
        const fileName = meta.file_name || "Mindmap";
        document.getElementById("filename").textContent = fileName;
        document.getElementById("raw-link").href = "/api/source";

        sourceTreeData = meta.tree;
        baseMaxTextWidth = meta.max_text_width || 28;
        baseRootTextWidth = meta.root_text_width || 36;
        browserWrapWidth = baseMaxTextWidth;
        defaultBrowserWrapWidth = baseMaxTextWidth;

        // EN: Markmap pixel width is disabled by default; wrapping is controlled explicitly by character widths.
        // RU: Пиксельная ширина markmap по умолчанию отключена; перенос управляется явно через символьные ширины.
        currentOptions.maxWidth = 0;
        defaultOptions.maxWidth = 0;
        syncSettingsControls();

        const container = document.getElementById("markmap-container");
        container.innerHTML = '<svg id="markmap-svg"></svg>';
        rebuildSourceRoot();
        if (!sourceRoot) {
            throw new Error("No valid mindmap content found in source");
        }
        presentationMode = Boolean(meta.start_presentation) && (sourceRoot.children || []).length > 0;
        presentationFocusLevel = 2;
        presentationBranchIndex = 0;
        presentationChildIndices = {};
        currentRoot = buildRenderedRoot();

        const svg = document.getElementById("markmap-svg");
        const { Markmap } = window.markmap;
        markmapInstance = Markmap.create(svg, {
            ...currentOptions,
            autoFit: true,
            color: (node) => node.payload?.color || "#5E35B1",
        });

        await Promise.resolve(markmapInstance.setData(currentRoot));
        markmapInstance.fit();
        updateFoldStatus();
        updatePresentationStatus();

        currentOptions.autoFit = false;

        document.getElementById("zoom-in").onclick = () => {
            markmapInstance.rescale(1.25);
        };
        document.getElementById("zoom-out").onclick = () => {
            markmapInstance.rescale(0.8);
        };
        document.getElementById("fit").onclick = () => {
            markmapInstance.fit();
        };

        initializeSettings();
    } catch (error) {
        console.error("Viewer error:", error);
        document.getElementById("markmap-container").innerHTML =
            `<div class="error"><div class="error-content">Error loading mind map: ${error.message}<br><br>Check browser console for details.</div></div>`;
    }
}

initializeKeyboardShortcuts();
window.addEventListener("load", loadViewer);
