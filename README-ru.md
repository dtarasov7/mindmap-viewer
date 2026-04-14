# mindmap-viewer

[![Python](https://img.shields.io/badge/Python-3.8%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.1.0-blue.svg)](CHANGELOG-rus.md)

## Screenshots
![mindmap-viewer screenshot 1](images/mindmap-viewer1.png)
![mindmap-viewer screenshot 2](images/mindmap-viewer2.png)

`mindmap-viewer` — это локальный viewer для mindmap в форматах:

- Markmap-подобный Markdown bullet format (`.mm`)
- PlantUML mindmap / WBS (`@startmindmap`, `@startwbs`)

TUI-рендеринг выполняется полностью локально на Python. В проект также входит встроенный web viewer, который отдается самим Python без nginx и внешних сервисов.

## Возможности

- Интерактивное отображение в терминале с 2D-раскладкой, похожей на mindmap
- Встроенный browser viewer, запускаемый самим Python-процессом
- Поддержка односторонней и двусторонней раскладки
- Сворачивание по видимому уровню клавишами `2`, `3`, `4`, `5`
- Возврат к полностью раскрытому виду по `0` или `Esc`
- Иерархический presentation mode в TUI и web
- Горизонтальная и вертикальная прокрутка, если карта не помещается
- Настраиваемая ширина переноса текста для обычных узлов и центральной темы
- Поддержка hotkey как в английской, так и в русской раскладке клавиатуры

## Требования

- Python 3
- Настоящий терминал для интерактивного режима
- Входные файлы в UTF-8

Скрипт использует только стандартную библиотеку Python.

## Запуск

```bash
python3 mindmap-viewer.py path/to/file.mm
python3 mindmap-viewer.py path/to/file.puml
```

Статический текстовый рендер без входа в TUI:

```bash
python3 mindmap-viewer.py path/to/file.mm --dump
```

Графический web viewer во встроенном HTTP-сервере:

```bash
python3 mindmap-viewer.py path/to/file.mm --web
python3 mindmap-viewer.py path/to/file.puml --web --host 0.0.0.0 --port 8080
python3 mindmap-viewer.py path/to/file.mm --web --presentation
python3 mindmap-viewer.py path/to/file.mm --web --max-text-width 20 --root-text-width 12
```

## Параметры командной строки

```bash
python3 mindmap-viewer.py FILE [--dump] [--web] [--presentation] [--host HOST] [--port PORT] [--max-text-width N] [--root-text-width N] [--layout right|both]
```

- `--dump`
  Напечатать текущую отрисованную сцену текстом и завершить работу.
- `--web`
  Запустить встроенный HTTP-сервер и открыть тот же mindmap в браузере как интерактивную SVG-схему.
- `--presentation`
  Сразу запустить иерархический presentation mode с фокусом на уровне `2`.
- `--host HOST`
  Адрес / интерфейс для `--web`. Значение по умолчанию: `127.0.0.1`.
- `--port PORT`
  TCP-порт для `--web`. Значение по умолчанию: `8000`.
- `--max-text-width N`
  Максимальная ширина переноса для не-корневых узлов. Значение по умолчанию: `28`.
- `--root-text-width N`
  Максимальная ширина переноса для центральной темы. Значение по умолчанию: `36`.
- `--layout right|both`
  Режим раскладки:
  - `right`: все ветки идут вправо от корня
  - `both`: первая половина веток второго уровня размещается справа, вторая — слева
  - TUI поддерживает оба режима, web сейчас всегда использует `right`

## Горячие клавиши

### Навигация

- `Up` / `Down` / `Left` / `Right`
- `h` `j` `k` `l`
- Русские аналоги: `р` `о` `л` `д`
- `PgUp` / `PgDn`
- `g` / `п` перейти в начало
- `G` / `П` перейти в конец

### Режимы отображения

- `2`, `3`, `4`, `5`
  В обычном режиме: показать дерево до выбранной глубины.
  В presentation mode: переключить presentation-level на `2..5`.
- `0` или `Esc`
  Полностью раскрыть карту и выйти из режима презентации.
- `m` / `ь`
  Переключить режим презентации.
- `n` / `т`
  Следующий узел текущего presentation-level в порядке дерева.
- `p` / `з`
  Предыдущий узел текущего presentation-level в порядке дерева.

### Вид / раскладка

- `+` / `=`
  Увеличить горизонтальный интервал между ветками.
- `-`
  Уменьшить горизонтальный интервал между ветками.
- `f` / `а`
  Выполнить fit и заново центрировать сцену.
- `q` / `й`
  Выход.

## Двусторонняя раскладка

Если в TUI включён `--layout both`, то:

- первая половина веток второго уровня отображается справа
- вторая половина — слева
- порядок соответствует обходу по часовой стрелке
- первая ветка находится справа вверху
- последняя ветка находится слева вверху

## Поддерживаемый ввод

### Markmap

Поддерживается:

- обычное bullet-дерево
- fenced markdown blocks
- вложенная иерархия bullet-элементов

### PlantUML

Поддерживается:

- `@startmindmap`
- `@startwbs`
- outline-узлы, записанные через `*`, `**`, `***`, ...

Для PlantUML mindmap последовательность `\n` внутри текста узла преобразуется в реальный перенос строки в TUI.

## Примечания

- TUI-рендерер сделан так, чтобы быть визуально ближе к browser-style mindmap, чем к обычному списку с отступами, но это всё ещё терминальный renderer.
- В TUI presentation mode полужирным выделяется весь активный presentation-path.
- `--dump` удобен для быстрой проверки без запуска curses-интерфейса.
- `--web` не требует curses и не использует nginx: Python сам отдаёт HTML, JavaScript и JSON с распарсенным деревом.
- Web viewer хранит browser-side JavaScript зависимости локально, поэтому может работать в изолированных средах без доступа в интернет.
- В web-режиме настройка `Wrap Width` стартует со значения `--max-text-width` и влияет только на обычные узлы.
- В web-режиме ширина центральной темы остаётся привязана к `--root-text-width`.
- В web presentation mode текст и линии вне активного presentation-path и поддерева отображаются более бледно.


## Автор

**Tarasov Dmitry**
- Email: dtarasov7@gmail.com

## Атрибуция
Части этого кода были сгенерированы с помощью ассистента
