# bladeRF Setup Procedure (Ubuntu)

This procedure builds libbladeRF and bladeRF-cli from source, updates the FX3
firmware, sets up the FPGA image, and generates the DC calibration tables.

- Host: Ubuntu 22.04 / 24.04
- Boards: bladeRF x40 / x115 (bladeRF1), bladeRF 2.0 micro xA4 / xA9

| Board                  | FPGA image       | Download file            |
|------------------------|------------------|--------------------------|
| bladeRF x40            | `hostedx40.rbf`  | `hostedx40-latest.rbf`   |
| bladeRF x115           | `hostedx115.rbf` | `hostedx115-latest.rbf`  |
| bladeRF 2.0 micro xA4  | `hostedxA4.rbf`  | `hostedxA4-latest.rbf`   |
| bladeRF 2.0 micro xA9  | `hostedxA9.rbf`  | `hostedxA9-latest.rbf`   |

Steps 1-3 are done once per host. Steps 4-7 are done once per board
(and again when new firmware or FPGA images are released).

---

## 1. Build and install the host software

```bash
sudo apt update
sudo apt install build-essential cmake git pkg-config \
     libusb-1.0-0-dev libncurses-dev

git clone --recursive https://github.com/Nuand/bladeRF.git
cd bladeRF/host
mkdir build && cd build
cmake ../
make -j$(nproc)
sudo make install
sudo ldconfig
```

This installs `libbladeRF`, `bladeRF-cli` and the udev rules under the
default prefix `/usr/local`.

To update later:

```bash
cd bladeRF
git pull
git submodule update --init --recursive
cd host/build
cmake ../ && make -j$(nproc) && sudo make install && sudo ldconfig
```

## 2. Allow access without sudo (udev rules)

`make install` installs udev rules that give the `plugdev` group access to
the bladeRF. Add your user to the group and reload the rules:

```bash
sudo usermod -aG plugdev $USER
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Log out and log in again (or reboot) so that the group change takes effect.
Check with `groups`; `plugdev` must be in the list.

## 3. Check that the board is detected

Connect the board to a USB 3.0 port.

```bash
bladeRF-cli -p
```

The output shows the board name, serial number and USB bus/address.
If it says `No devices found` or a permission error, see Troubleshooting.

## 4. Update the FX3 firmware

Download the latest firmware image from https://www.nuand.com/fx3_images/
and verify the checksum:

```bash
wget https://www.nuand.com/fx3_images/bladeRF_fw_latest.img
wget https://www.nuand.com/fx3_images/bladeRF_fw_latest.img.sha256sum
sha256sum -c bladeRF_fw_latest.img.sha256sum
```

Write it to flash:

```bash
bladeRF-cli -f bladeRF_fw_latest.img
```

Do not disconnect the board while the firmware is being written.
When it finishes, power-cycle the board (unplug and replug the USB cable).

## 5. Set up the FPGA image

The FPGA is volatile and must be loaded every time the board is powered on.
Download the image for your board (see the table above) from
https://www.nuand.com/fpga_images/:

```bash
# Example for bladeRF x115
wget https://www.nuand.com/fpga_images/hostedx115-latest.rbf
```

Choose one of the following two methods.

### Method A: Load from the host (recommended)

libbladeRF loads the FPGA image automatically when a program opens the board,
if it finds the file in its search path. The file must be renamed to the name
in the "FPGA image" column of the table.

```bash
mkdir -p ~/.config/Nuand/bladeRF
cp hostedx115-latest.rbf ~/.config/Nuand/bladeRF/hostedx115.rbf
```

libbladeRF searches the following directories in this order and uses the
first file it finds:

1. The current directory
2. `~/.config/Nuand/bladeRF/`
3. `~/.Nuand/bladeRF/`
4. `/usr/local/etc/Nuand/bladeRF/` (install prefix)
5. `/usr/local/share/Nuand/bladeRF/` (install prefix)
6. `/etc/Nuand/bladeRF/`
7. `/usr/share/Nuand/bladeRF/`

For a system-wide setup (all users), use `/etc/Nuand/bladeRF/` with `sudo`.
To update the FPGA image, replace the file and power-cycle the board.

### Method B: Store in the board's flash (autoload)

The board loads the FPGA image from its own flash at power-on. This works on
any host without copying files, but the flash must be rewritten every time the
FPGA image is updated.

```bash
bladeRF-cli -L hostedx115-latest.rbf    # write to flash
bladeRF-cli -L X                        # disable autoload (erase)
```

Note: When autoload is enabled, the FPGA is already loaded when a program
opens the board, so the file in the host search path (Method A) is not used.
Do not mix the two methods.

## 6. Check the versions

```bash
bladeRF-cli -e version
bladeRF-cli -e info
```

`version` shows the libbladeRF, bladeRF-cli, FX3 firmware and FPGA versions.
If the FPGA version shows `Unknown (FPGA not loaded)`, the FPGA image was not
loaded; check the
file name and directory in Step 5.
`info` shows the board name, serial number, FPGA size and USB speed
(`SuperSpeed` is expected on a USB 3.0 port).

## 7. Generate the DC calibration tables (bladeRF x40 / x115 only)

The DC calibration tables correct the DC offset of the LMS6002D for each
frequency. This step is only for bladeRF x40 / x115. On bladeRF 2.0 micro,
the AD9361 calibrates itself, and bladeRF-cli refuses to run this command.

The FPGA image must be loaded (Step 5) before calibration.
Run bladeRF-cli in a writable directory:

```bash
cd ~/.config/Nuand/bladeRF
bladeRF-cli -i
```

At the `bladeRF>` prompt, run:

```
cal table dc rx
cal table dc tx
quit
```

Each command sweeps the full frequency range and takes a few minutes. They
write `<serial>_dc_rx.tbl` and `<serial>_dc_tx.tbl` to the current directory.

libbladeRF loads the tables automatically when the board is opened, from the
same search path as the FPGA image (Step 5, Method A). Running the commands in
`~/.config/Nuand/bladeRF` puts the tables there directly. If you ran them in
another directory, copy them:

```bash
cp *_dc_rx.tbl *_dc_tx.tbl ~/.config/Nuand/bladeRF/
```

The file names include the serial number, so tables for several boards can be
kept in the same directory.

Check that the tables are loaded:

```bash
bladeRF-cli -v debug -e info 2>&1 | grep -i calibration
```

The debug log shows `Loading RX calibration image ...` and
`Loading TX calibration image ...` with the file paths.

---

## Troubleshooting

| Symptom | Cause / Fix |
|---|---|
| `No devices found` | Check the USB cable and port. Run `lsusb` and look for vendor ID `2cf0` (bladeRF) or `1d50` (older bladeRF1). |
| `Insufficient permissions for the requested operation` | The udev rules or the group setting is not active. Redo Step 2 and log in again. |
| `error while loading shared libraries: libbladeRF.so` | Run `sudo ldconfig`. |
| FPGA version is `Unknown (FPGA not loaded)` | The FPGA image was not found. Check the file name (e.g. `hostedx115.rbf`, not `hostedx115-latest.rbf`) and the directory. |
| Warning about FPGA / firmware version mismatch | Update the host software (Step 1), the firmware (Step 4) and the FPGA image (Step 5) to the latest versions together. |
| USB speed is `HighSpeed` | The board is on a USB 2.0 port or hub. Use a USB 3.0 port for high sample rates. |
