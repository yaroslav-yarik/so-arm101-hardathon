# Телеуправление SO-ARM101

Кейс № 2 хардатона «Ген инженера». В репозитории лежат код телеуправления и веб-панели, калибровки стенда и материалы защиты.

- `Защита SO-ARM101.pptx` — презентация с замером задержки и встроенным видео на пятом слайде.
- `Демонстрация SO-ARM101.mp4` — отдельная копия ролика без звука.
- `assets/stand/` — фото стенда и исходное видео, по которому измеряли задержку.
- `calibration/` — калибровки чёрной и белой рук со стенда.

## Веб-панель без роботов

Из корня проекта запустите `python3 robot_panel.py --demo-only` и откройте http://127.0.0.1:8765. Режим демонстрации использует симуляцию.

## Запуск на Linux с теми же манипуляторами

Понадобятся Python 3.12 и доступ на чтение и запись к обоим последовательным USB-портам.

```bash
python3.12 -m venv .robot-env/venv
.robot-env/venv/bin/python -m pip install 'lerobot[feetech]==0.7.0'
mkdir -p .robot-env/data/calibration
cp -n calibration/*.json .robot-env/data/calibration/
ls -l /dev/serial/by-id/
```

Если подключаете другие контроллеры, обновите идентификаторы USB в `teleop.sh` и `robot_panel.py` и выполните калибровку командами `./teleop.sh calibrate-leader` и `./teleop.sh calibrate-follower`.

- `./teleop.sh start` — запустить телеуправление через LeRobot.
- `./teleop.sh start-elbow` — запустить управление одним локтем.
- `.robot-env/venv/bin/python robot_panel.py` — запустить веб-панель с доступом к оборудованию. В браузере выберите «Манипуляторы» и направление.
