# RUTOLL MistServer Watchdog 1.1.0

Пример установки, Astra Linux 1.8, systemd, Python 3.9+ (/usr/bin/python3), coreutils. Интернета, pip и Docker не требует. Нужен доступ к локальному HTTP API MistServer. Для установки используйте доверенный архив и распакуйте в отдельный каталог.

## Установка на 192.0.2.49

Из каталога пакета выполните

    sha256sum -c SHA256SUMS
    sudo ./install.sh --listen 192.0.2.49 --camera-network 192.0.2.0/24 --prometheus 192.0.2.46 --monitor-only
    sudo systemctl status rutoll-mistserver-watchdog --no-pager
    sudo journalctl -u rutoll-mistserver-watchdog -n 25 --no-pager
    curl --noproxy '*' -fsS http://192.0.2.49:9417/metrics | grep -E '^rutoll_mist_(api_up|configured_streams|monitored_streams|online_streams) '

После двух опросов (примерно через 60–90 секунд) проверьте число камер. При первом замере нет предыдущей временной метки для подтверждения движения. Для включения восстановления выполните

    sudo ./install.sh --listen 192.0.2.49 --camera-network 192.0.2.0/24 --prometheus 192.0.2.46 --enable-recovery

Можно сразу выполнить вторую команду установки. Повторный запуск сохраняет прежний конфиг watchdog, изменяя только переданные параметры. Флаг --prometheus заменяет список разрешённых адресов на указанный источник, адрес прослушивания и localhost. Для первичной установки без флагов включено восстановление и прослушивается только 127.0.0.1. Настройки и служба MistServer не изменяются. Внешний доступ к TCP/9417 разрешите только с узла мониторинга. При Docker/NAT проверьте фактический IP источника в случае HTTP 403. Экспортёр работает по HTTP без TLS, адреса камер и имена потоков видны разрешённым клиентам.

## Настройки

/etc/rutoll-mistserver-watchdog/watchdog.json принадлежит root, режим 0600. Watchdog работает от root с пустым CapabilityBoundingSet для чтения принадлежащего root файла /etc/mistserver.conf (0600). API доступен только на 127.0.0.1 с заданным api_port. Пароли в архив не включены, из RTSP URL берутся только адрес и порт. Служба не использует FFmpeg. В /var/lib/rutoll-mistserver-watchdog/state.json записываются только имена потоков и время попыток. Если адреса камер изначально в другой сети, сначала исправьте camera_networks в watchdog.json пакета и обновите SHA256SUMS после проверки исходной суммы.

Учитываются RTSP с числовым IPv4 из camera_networks, always_on=true и именами из букв ASCII, цифр, точки, дефиса и подчёркивания. exclude содержит точные имена исключённых потоков. Инвентарь перечитывается при каждом опросе. Нулевой список считается ошибкой. Для других типов источников сравнивайте configured_streams и monitored_streams. Для проверки без сбросов запустите

    sudo /usr/bin/python3 -I -B /opt/rutoll-mistserver-watchdog/watchdog.py --check

Это отдельный запуск, который не отключает уже работающую службу. После изменения настроек примените

    sudo systemctl restart rutoll-mistserver-watchdog

## Логика восстановления

Раз в 60 с проверяются status, inputs, tracks, lastms. Рост lastms означает движение медиаданных. Декодирование видео и воспроизведение в браузере не проверяются. При отсутствии потока в active_streams либо Offline выполняется TCP-проверка порта источника (по умолчанию 554). Если TCP доступен, после 3 последовательных проблемных проверок выполняется повторная проверка адреса, TCP и API. Для сброса требуется хотя бы один другой поток с движущейся меткой времени. В одном цикле обрабатывается максимум два потока. Начиная с первого обнаружения проблемы до третьей проверки проходит примерно 120 секунд. При отсутствии всех входов, ошибке API или недоступности TCP автоматического сброса нет.

nuke_stream прерывает сессии выбранного потока. При always_on источник должен запуститься заново. Через 30 с проверяются Online, вход и наличие дорожек. Рост lastms подтверждается последующими циклами. Лимит 3 попытки на поток за скользящий час сохраняется до отправки команды, включая попытки с неопределённым исходом. После каждой попытки нужны новые наблюдения. NO_INPUT и NO_TRACKS только диагностируются. При неизменном lastms выставляется stalled. Сброс stalled по умолчанию выключен. Для включения задайте recover_stalled=true, учитывая риск прервать просмотр. auto_recover=false отключает все сбросы. Watchdog не очищает /dev/shm, не перезапускает MistServer и не меняет пароли.

## Prometheus

На 192.0.2.46 проверьте curl --noproxy '*' -fsS http://192.0.2.49:9417/metrics. Вставьте элемент из prometheus-job.yml в существующий scrape_configs, подключите mistserver.rules.yml через rule_files с путём, доступным внутри контейнера Prometheus. Проверьте promtool check rules и promtool check config с соответствующими путями, затем перечитайте конфигурацию Prometheus. При смене job_name исправьте фильтр в правилах. Прямой отправки в D5 нет. Маршрутизация оповещений выполняется внешним Alertmanager.

Полезные запросы PromQL

    rutoll_mist_stream_state{state=~"offline|no_input|no_tracks|stalled"}
    sum by (zone) (rutoll_mist_stream_up == bool 1)
    rutoll_mist_tcp_up == 0
    increase(rutoll_mist_reset_results_total{result="ok"}[1h])
    100 * (1 - rutoll_mist_ram_available_bytes / rutoll_mist_ram_total_bytes)

Метки потоков — stream, ip, zone, camera. stream_up=-1 означает, что измерений недостаточно, tcp_up=-1 означает, что TCP отдельно не проверялся. downtime_seconds показывает длительность наблюдаемой ошибки с начала последовательности. При сбое опроса сохраняются последние данные, смотрите api_up и last_success_timestamp_seconds. Счётчики Prometheus сбрасываются при перезапуске watchdog. История лимитов сохраняется.

## Остановка и удаление

    sudo systemctl disable --now rutoll-mistserver-watchdog
    sudo ./uninstall.sh

Настройки и история остаются для повторной установки. Тест без доступа к камерам и реальному MistServer выполняется из каталога пакета командой python3 -B test_watchdog.py.

Документация API
https://docs.mistserver.org/mistserver/integration/api/calls/active_streams/
https://docs.mistserver.org/mistserver/integration/api/calls/nuke_stream/
