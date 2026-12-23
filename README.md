# Lavender Battery

Battery charge controller for the Redmi Note 7 (`lavender`) running Linux. It keeps the battery between configurable charge limits, stops charging when overheated, supports holding charge, and exposes a small web interface.

One Docker container. Supports Linux **amd64** and **arm64**.

## Installation

You need Docker Compose and a phone with the `qcom-battery`, `pm660-charger` and `extcon0` sysfs interfaces.

Create a project directory, download the Compose file and environment template, then start the service:

```sh
mkdir -p ~/lavender-battery
cd ~/lavender-battery
curl -fsSL https://raw.githubusercontent.com/vapenyk/lavender-battery/main/compose.yml -o compose.yml
curl -fsSL https://raw.githubusercontent.com/vapenyk/lavender-battery/main/.env.example -o .env
chmod 600 .env
```

Set `PASSWORD` in `.env`, then run:

```sh
docker compose up -d
```

Open `http://PHONE_ADDRESS:8787` and sign in with `admin` and the password from `.env`.

| Variable | What to set |
| --- | --- |
| `PASSWORD` | Web interface password for the `admin` user. Required. |
| `CHARGE_PORT` | Host port published by the container. Defaults to `8787`. |
| `CHARGE_IMAGE` | Image to run. Defaults to `ghcr.io/vapenyk/lavender-battery:edge`. |

The Compose file expects these host paths:

- `/sys/class/power_supply/qcom-battery`
- `/sys/class/power_supply/pm660-charger`
- `/sys/class/extcon/extcon0`

The service stores its files in `./data`:

- `config.json` — limits, temperature threshold and mode from the web interface.
- `state.json` — current charging cycle, preserved across container restarts.

## Updates

The default image is [ghcr.io/vapenyk/lavender-battery:edge](https://github.com/vapenyk/lavender-battery/pkgs/container/lavender-battery). Update through Arcane or run:

```sh
docker compose pull
docker compose up -d
```

There are no versioned releases. The `edge` image is built manually from `main`; each build also publishes a `sha-<commit>` tag.

## Development

To build the image locally from the current source tree:

```sh
docker compose -f compose.yml -f compose.build.yaml up -d --build
```

To publish `edge`, go to **Actions → Edge image → Run workflow** and choose `main`. From the CLI:

```sh
gh workflow run edge.yml --ref main
```

Ordinary commits and pushes to `main` do not trigger a build.

MIT license.
