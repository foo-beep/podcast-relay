# podcast-relay

A lightweight podcast catcher and radio stream recorder for low-end Linux hardware (Fedora).

## Features

- **Podcast management**: RSS feed monitoring, automatic download, and conversion to Opus audio
- **Radio recording**: Capture radio streams to disk with on-the-fly Opus conversion
- **HTTP streaming**: Serve converted podcasts and live radio streams over HTTP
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
# Clone the repository
git clone https://github.com/foo-beep/podcast-relay.git
cd podcast-relay

# Create system user
sudo useradd -r -s /bin/false podcast-relay

# Create directories
sudo mkdir -p /srv/podcast-relay/{bin,data/{podcasts,radio},logs}
sudo cp -r bin/* /srv/podcast-relay/bin/
sudo cp config.yml /srv/podcast-relay/

# Set permissions
sudo chown -R podcast-relay:podcast-relay /srv/podcast-relay

# Install Python dependencies
sudo pip3 install -r requirements.txt

# Install systemd services
sudo cp systemd/* /etc/systemd/system/
sudo systemctl daemon-reload

# Enable and start services
sudo systemctl enable --now podcast-relay-podcasts.timer
sudo systemctl enable --now podcast-relay-radio.service
sudo systemctl enable --now podcast-relay-web.service
sudo systemctl enable --now podcast-relay-cleanup.timer
```

## Configuration

Edit `/srv/podcast-relay/config.yml`:

```yaml
# HTTP server settings
http:
  host: 0.0.0.0
  port: 8080
  base_url: http://your-vps.example.com:8080  # Change this!

# Podcast settings
podcast:
  opus_bitrate: 16k
  opus_sample_rate: 16000
  opus_channels: 1
  deletion_grace_hours: 24
  feed:
    title: "My Podcast Relay"
    max_episodes: 50

# Radio streams to record
radio:
  streams:
    - name: "My Favorite Radio"
      url: "http://stream.example.com:8000/live"
```

## Usage

### Add a podcast feed

```bash
python3 /srv/podcast-relay/bin/podcast-cli.py add-feed https://example.com/feed.xml
```

### List feeds

```bash
python3 /srv/podcast-relay/bin/podcast-cli.py list-feeds
```

### Manually check for new episodes

```bash
python3 /srv/podcast-relay/bin/podcast-cli.py check
```

### Generate RSS feed

```bash
python3 /srv/podcast-relay/bin/feed-generator.py
```

### Subscribe to the RSS feed

Point your podcast client to: `http://your-vps.example.com:8080/feed.xml`

### Radio streams

Add streams to `config.yml` under `radio.streams`, then the radio-streamer service will start recording them automatically.

## Audio Specifications

| Type | Codec | Bitrate | Sample Rate | Channels |
|------|-------|---------|-------------|----------|
| Podcasts | Opus | 16 kbps | 16 kHz | Mono |
| Radio | Opus | 32 kbps | 22.05 kHz | Stereo |

## Cleanup Policies

- **Podcasts**: Deleted 24 hours after being served via HTTP at least once
- **Radio recordings**: Deleted after 8 hours

## HTTP Endpoints

| Endpoint | Description |
|----------|-------------|
| `/feed.xml` | RSS feed of converted podcasts |
| `/podcasts/<filename>.opus` | Download a podcast episode |
| `/radio/live` | Live radio stream (placeholder) |
| `/health` | Health check |

## License

MIT
