# Публикация WristVault на GitHub

Проект уже вычищен от персональных секретов: адрес личного сервера, Watch API key
и PIN в исходниках отсутствуют (проверено поиском по всему дереву и внутри
собранного пакета `.zab`).

## Что не коммитить

`.gitignore` уже исключает: `*.zab`, `*.zvd`, `*.mp4`, папку `encoded/`,
`cool-project/app-side/config.js`, `cool-project/dist/`, `.zeus/`,
`node_modules/` и `.env`. Готовую серию `encoded/deathnote-s01e01.zvd`
(13 МБ) в репозиторий не кладите — это бинарник на 13 МБ, а не исходник;
при желании раздавайте его через GitHub Releases отдельным ассетом.

## Как опубликовать

```bash
cd wristvault-render
git init -b main
git add .
git status        # проверьте: в списке нет .zab/.zvd/.mp4/config.js
git commit -m "WristVault 1.1.0: ZVD-5 видео на часах, настройки без секретов"
git remote add origin https://github.com/<ваш-юзернейм>/wristvault.git
git push -u origin main
```

## Настройка у пользователей (и у вас)

После установки приложения на часы откройте настройки WristVault в приложении
Zepp на телефоне и заполните: URL сервера, Watch API key и PIN галереи.
Значения хранятся в settingsStorage телефона и не вшиваются в `.zab` —
пересборка приложения при смене сервера не нужна.

PIN офлайн-входа «Смотреть» проверяется самими часами: перед своей сборкой
заполните `cool-project/utils/constants.js` → `WATCH_PIN` локально
(не коммитить — либо держите пустым, тогда офлайн-вход закрыт).
