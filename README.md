# podcast-relay

A lightweight podcast catcher and on-demand radio stream recorder for low-end Linux hardware (Fedora).

## Features

- **Podcast management**: RSS feed monitoring, automatic download, and conversion to Opus audio
- **Cover art**: Embed episode artwork in converted Opus files and include it in the generated RSS feed
- **On-demand radio recording**: Start recording a station when a listener connects and stop after a reconnect grace period
- **HTTP streaming**: Serve converted podcasts and live station-specific Ogg Opus streams over HTTP
- **RSS feed generation**: Generate a podcast RSS feed from converted episodes
- **Automatic cleanup**: Delete old files to save disk space
- **Low resource usage**: Designed for low-end hardware with `nice`/`ionice`

## Requirements

- Fedora Linux (or similar)
- Python 3.8+
- ffmpeg with libopus support
- systemd

## Installation

```bash
git clone https://github.com/foo-beep/podcast-relay.git
cd podcast-relay

sudo useradd -r -s /bin/false podcast-relay
sudo mkdir -p /srv/podcast-relay/{bin,data/{podcasts,radio},logs}
sudo cp -r bin/* /srv/podcast-relay/bin/
sudo cp config.yml /srv/podcast-relay/
sudo chown -R podcast-relay:podcast-relay /srv/podcast-relay

sudo pip3 install -r requirements.txt

sudo cp systemd/* /etc/systemd/system/
sudo systemctl daemon-reload

sudo systemctl enable --now podcast-relay-podcasts.timer
sudo systemctl enable --now podcast-relay-web.service
sudo systemctl enable --now podcast-relay-cleanup.timer
```

If upgrading from an earlier version, disable the old continuous radio service:

```bash
sudo systemctl disable --now podcast-relay-radio.service
```

## Configuration

Edit `/srv/podcast-relay/config.yml`:

```yaml
http:
  host: 0.0.0.0
  port: 8080
  base_url: http://your-vps.example.com:8080

podcast:
  opus_bitrate: 16k
  opus_sample_rate: 16000
  opus_channels: 1
  deletion_grace_hours: 24
  recency_days: 5
  max_downloads_per_check: 50
  feed:
    title: "My Podcast Relay"
    max_episodes: 50

radio:
  opus_bitrate: 32k
  opus_sample_rate: 24000
  opus_channels: 2
  deletion_max_age_hours: 8
  startup_buffer_seconds: 10
  disconnect_grace_seconds: 30
  buffer_seconds: 10
  streams:
    - name: "My Favorite Radio"
      url: "http://stream.example.com:8000/live"
```

`recency_days` limits eligibility to episodes published within that many days. `max_downloads_per_check` caps new episode download attempts across all feeds on each check. Episodes without a usable publication date are included. `feed.max_episodes` only controls how many converted episodes appear in the generated RSS feed.

Radio uses 24 kHz because libopus does not support 22050 Hz. `startup_buffer_seconds` controls the initial buffering delay before audio is sent to a client. `disconnect_grace_seconds` keeps recording active after the last client disconnects so a short network interruption can resume the same session. `buffer_seconds` controls how much recent audio is sent when a client reconnects.

## Usage

### Add a podcast feed

```bash
sudo -u podcast-relay python3 /srv/podcast-relay/bin/podcast-cli.py add-feed https://example.com/feed.xml
```

### Import multiple feeds

Create a text file with one RSS URL per line. Blank lines and lines starting with `#` are ignored, and duplicate feeds are skipped. Make sure the file is readable by the `podcast-relay` user.

```text
https://example.com/feed-one.xml
https://example.com/feed-two.xml
```

```bash
sudo -u podcast-relay python3 /srv/podcast-relay/bin/podcast-cli.py import-feeds /path/to/feeds.txt
```

### List feeds

```bash
sudo -u podcast-relay python3 /srv/podcast-relay/bin/podcast-cli.py list-feeds
```

### Manually check for new episodes

Cover art is downloaded and embedded during new episode conversion. Existing episodes are not reprocessed automatically.

```bash
sudo -u podcast-relay python3 /srv/podcast-relay/bin/podcast-cli.py check
```

### Generate RSS feed

```bash
sudo -u podcast-relay python3 /srv/podcast-relay/bin/feed_generator.py
```

### Subscribe to the RSS feed

Point your podcast client to: `http://your-vps.example.com:8080/feed.xml`

### Radio streams

Add stations under `radio.streams` in `config.yml`. The web service lists them at `/radio` and provides a station-specific stream URL such as:

```text
http://your-vps.example.com:8080/radio/my-favorite-radio
```

Connecting to a station URL starts recording and streaming. When the last client disconnects, recording continues for `disconnect_grace_seconds`; if no client reconnects, the session stops and the recording is finalized. Recordings are stored in `/srv/podcast-relay/data/radio`.

## Audio Specifications

| Type | Codec | Bitrate | Sample Rate | Channels |
|------|-------|---------|-------------|----------|
| Podcasts | Opus | 16 kbps | 16 kHz | Mono |
| Radio | Opus | 32 kbps | 24 kHz | Stereo |

Radio streams use an Ogg container with Opus audio and are served as `audio/ogg`.

## Cleanup Policies

- **Podcasts**: Deleted 24 hours after being served via HTTP at least once
- **Radio recordings**: Deleted after 8 hours

## HTTP Endpoints

| Endpoint | Description |
|----------|-------------|
| `/feed.xml` | RSS feed of converted podcasts |
| `/podcasts/<filename>.opus` | Download a podcast episode |
| `/radio` | List configured radio stations and stream paths |
| `/radio/<station-slug>` | On-demand Ogg Opus radio stream and recording |
| `/health` | Health check |

Station slugs are lowercase names with spaces and punctuation replaced by hyphens. For example, `My Favorite Radio` becomes `my-favorite-radio`.

## License

MIT
