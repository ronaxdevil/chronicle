# Bundled `rclone` Binary (ARM64 Linux)

Chronicle uses `rclone` strictly **on-demand** for cloud save backups—zero background daemons.

Before building a release `.muxapp`, run:

```sh
./bin/fetch_rclone.sh
```

This downloads the official static `linux-arm64` `rclone` binary into `bin/rclone`. If `bin/rclone` is not bundled, Chronicle automatically falls back to any system `rclone` installed on `$PATH`.
