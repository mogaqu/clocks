# WristVault — галерея для Amazfit T-Rex 3

WristVault состоит из Zepp OS-приложения, Python/FastAPI API и потокового MP4→ZVD-4 encoder. Часы не хранят видео в пакете установки: они получают выбранный `.zvd` из каталога сервера через Side Service телефона и Zepp TransferFile.

## Что умеет сервер

- `GET /admin` — страница загрузки MP4. Администратор вводит `ADMIN_API_KEY`, выбирает MP4 до **50 MiB**, задаёт название и видит ход загрузки/кодирования. Ключ не сохраняется приложением в браузере.
- `POST /api/admin/uploads` — потоковая загрузка MP4 с серверной проверкой лимита. Входной файл пишется на временный диск небольшими блоками, затем попадает в MongoDB GridFS и ставится в очередь.
- Один фоновый worker последовательно скачивает source из GridFS во временный файл, запускает потоковый encoder, проверяет ZVD и сохраняет результат обратно в GridFS. После обработки исходный MP4 удаляется.
- `GET /api/admin/jobs/{id}` — статус задачи; страница `/admin` проверяет его автоматически.
- `GET /api/admin/videos` и `DELETE /api/admin/videos/{id}` — список и удаление файлов из GridFS; страница `/admin` показывает каталог и удаляет ролики, чтобы освобождать лимит M0.
- `GET /api/videos` и Range-скачивание `.zvd` для приложения часов. Каталог/очередь и файлы находятся в MongoDB; Render filesystem нужен только для временных файлов.
- Telegram webhook остаётся опциональным; отправители можно ограничить `TELEGRAM_ALLOWED_USER_IDS`.

Для файлов больше 16 MiB используется GridFS: MongoDB сохраняет их частями в отдельной паре коллекций, а не одним BSON-документом. Официальное описание: [MongoDB GridFS](https://www.mongodb.com/docs/manual/core/gridfs/).

**Входной лимит — 50 MiB (52 428 800 байт).** Результат ZVD ограничен `MAX_ZVD_BYTES` (128 MiB по умолчанию). ZVD предназначен для часов, поэтому конверсия не гарантирует, что любой ролик будет меньше исходного: размер зависит от движения и длительности. В полном локальном тесте исходник 12,79 MB / 23 минуты дал ZVD 7,75 MiB.

## Free MongoDB Atlas

Для бесплатного личного теста подойдёт MongoDB Atlas **Free / M0**. Blueprint просит только `MONGODB_URI`; S3 и отдельный объектный сервис больше не нужны. У M0 жёсткий лимит **0,5 GB (512 MB)** на документы и индексы, включая чанки GridFS; это не безлимитный архив. Исходник удаляется после кодирования, но на время задачи в базе одновременно лежат вход и выход. На M0 нет обычных автоматических резервных копий — сохраняйте исходники у себя. Официальные ограничения: [Atlas Free Cluster Limits](https://www.mongodb.com/docs/atlas/reference/free-shared-limitations/).

## Подготовка и запуск на Render

`render.yaml` лежит в корне и запускает Python из корня репозитория, чтобы encoder также попал в deploy. Чтобы создать сервис:

1. Создайте бесплатный MongoDB Atlas кластер **M0**, базу/пользователя и скопируйте URI подключения. Добавьте Render в список разрешённых IP Atlas; для хобби-деплоя обычно используют `0.0.0.0/0`, но тогда надёжно защитите базу длинным паролем и не публикуйте URI.
2. Загрузите проект в GitHub-репозиторий и в Render выберите **New → Blueprint**, затем подключите репозиторий. Render читает `render.yaml` из корня.
3. При синхронизации Blueprint внесите URI в `MONGODB_URI`. Blueprint сам создаёт отдельные случайные `WATCH_API_KEY`, `ADMIN_API_KEY` и `TELEGRAM_WEBHOOK_SECRET`.
4. После deploy проверьте `https://<имя-сервиса>.onrender.com/health`; страницу загрузки откройте по `https://<имя-сервиса>.onrender.com/admin`.
5. Скопируйте `ADMIN_API_KEY` из Environment Render в форму `/admin`. Для приложения часов в настройках укажите URL сервиса и **`WATCH_API_KEY`**. Не вставляйте `ADMIN_API_KEY` в часы и не отправляйте секреты в чат.

В Blueprint стоит Render `free` в регионе Frankfurt и один Uvicorn worker. Free Web Service засыпает после 15 минут без входящих запросов; во время упаковки оставляйте страницу `/admin` открытой, она опрашивает задачу каждые 2,5 секунды. Для постоянной работы без сна понадобится платный always-on тариф. См. [ограничения Render Free](https://render.com/docs/free).

## Загрузка MP4 через API

Можно использовать веб-страницу `/admin` или отправить сырой файл напрямую (не `multipart/form-data`):

```bash
curl -X POST 'https://<имя-сервиса>.onrender.com/api/admin/uploads' \
  -H 'X-API-Key: <ADMIN_API_KEY>' \
  -H 'X-Video-Title-Encoded: Episode%201' \
  -H 'Content-Type: video/mp4' \
  --data-binary @episode.mp4
```

Ответ `202` содержит ID задачи. Проверить её можно так:

```bash
curl 'https://<имя-сервиса>.onrender.com/api/admin/jobs/<JOB_ID>' \
  -H 'X-API-Key: <ADMIN_API_KEY>'
```

Когда `status` станет `ready`, видео появится во вкладке «СЕРВЕР» в приложении. Готовый ZVD самодостаточный: PNG-ключи встроены в один файл. Удалить ненужный ролик и освободить место можно кнопкой «Удалить» на `/admin` либо запросом:

```bash
curl -X DELETE 'https://<имя-сервиса>.onrender.com/api/admin/videos/<VIDEO_ID>' \
  -H 'X-API-Key: <ADMIN_API_KEY>'
```

### Лимит Telegram

Стандартный облачный Telegram Bot API скачивает через `getFile` файлы до 20 MB. Для больших видео используйте `/admin`; для отправки более крупных видео непосредственно через Telegram потребуется отдельный локальный Bot API Server.

## Кодирование локально

Нужны зависимости из `server/requirements.txt`:

```bash
python encoder/zvd_stream_encoder.py input.mp4 --out output --fps 6 --w 160 --h 120 --colors 16
```

Профиль сервера: 6 fps, 160×120, палитра до 16 цветов, `diff-thresh=32`, максимум 240 прямоугольников на кадр. Encoder использует ограниченную выборку и обрабатывает кадры потоком.

## Сборка приложения Zepp OS

Требуются Node.js 22+ и Zeus CLI. Сборочный скрипт закрепляет версии Zeus CLI и helper-пакета:

```bash
cd watch-app
npm install
npm test
npm run build
```

`app.json` сохраняет `appId: 25439` исходного проекта и целевые профили T-Rex 3. Для публикации через собственный аккаунт Zepp замените appId на выданный аккаунту. `npm run build` подтверждает сборку пакета, но не заменяет физическую проверку установки и передачи на часах.

## Проверки

```bash
python -m unittest discover -s tests -v
python -m py_compile server/app/main.py server/app/zvd.py encoder/zvd_encoder_v5.py encoder/zvd_stream_encoder.py
cd watch-app && npm test && npm run build
```

PIN в приложении — только блокировка интерфейса, не шифрование видео.
