import struct, hashlib, os, stat

orig_boot = "linux_dev/backup/boot.img"
kernel_path = "linux_dev/boot_unpack/kernel"
busybox_path = "linux_dev/boot_unpack/busybox.static"
out_boot = "linux_dev/linux-boot.img"

init_script = b"""#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
/bin/busybox --install -s /bin
mkdir -p /proc /sys /dev /mnt/data /newroot
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mdev -s

i=0
while [ ! -b /dev/mmcblk0p1 ] && [ $i -lt 50 ]; do
  mdev -s
  usleep 200000
  i=$((i + 1))
done

mount -t ext4 -o rw,noatime /dev/mmcblk0p1 /mnt/data
if [ -x /mnt/data/linux/sbin/init ]; then
  mount --bind /mnt/data/linux /newroot
  mkdir -p /newroot/proc /newroot/sys /newroot/dev
  mount --move /proc /newroot/proc
  mount --move /sys /newroot/sys
  mount --move /dev /newroot/dev
  exec /bin/busybox switch_root /newroot /sbin/init
fi

echo "Failed to switch_root to /mnt/data/linux" > /dev/kmsg 2>/dev/null || true
exec /bin/sh
""".replace(b"\r\n", b"\n")

def cpio_entry(name: str, mode: int, data: bytes = b"", nlink: int = 1, ino: int = 1) -> bytes:
    name_b = name.encode("ascii") + b"\x00"
    header = (
        "070701"
        f"{ino:08x}"
        f"{mode:08x}"
        f"{0:08x}"      # uid
        f"{0:08x}"      # gid
        f"{nlink:08x}"
        f"{0:08x}"      # mtime
        f"{len(data):08x}"
        f"{0:08x}"      # devmajor
        f"{0:08x}"      # devminor
        f"{0:08x}"      # rdevmajor
        f"{0:08x}"      # rdevminor
        f"{len(name_b):08x}"
        f"{0:08x}"      # check
    ).encode("ascii")
    rec = header + name_b
    pad1 = (4 - (len(rec) % 4)) % 4
    rec += b"\x00" * pad1
    rec += data
    pad2 = (4 - (len(rec) % 4)) % 4
    rec += b"\x00" * pad2
    return rec

busybox_bin = open(busybox_path, "rb").read()
entries = [
    ("bin", stat.S_IFDIR | 0o755, b"", 2, 1),
    ("proc", stat.S_IFDIR | 0o755, b"", 2, 2),
    ("sys", stat.S_IFDIR | 0o755, b"", 2, 3),
    ("dev", stat.S_IFDIR | 0o755, b"", 2, 4),
    ("mnt", stat.S_IFDIR | 0o755, b"", 2, 5),
    ("newroot", stat.S_IFDIR | 0o755, b"", 2, 6),
    ("bin/busybox", stat.S_IFREG | 0o755, busybox_bin, 1, 7),
    ("bin/sh", stat.S_IFLNK | 0o777, b"busybox", 1, 8),
    ("init", stat.S_IFREG | 0o755, init_script, 1, 9),
    ("TRAILER!!!", 0, b"", 1, 0),
]

ramdisk = b"".join(cpio_entry(*e) for e in entries)
# Pad ramdisk to 4 bytes / 512 bytes
if len(ramdisk) % 512:
    ramdisk += b"\x00" * (512 - (len(ramdisk) % 512))

orig_hdr = open(orig_boot, "rb").read(2048)
vals = list(struct.unpack("<10I", orig_hdr[8:48]))
# vals: kernel_size, kernel_addr, ramdisk_size, ramdisk_addr, second_size, second_addr, tags_addr, page_size, dt_size, unused
kernel = open(kernel_path, "rb").read()
page_size = vals[7]
vals[0] = len(kernel)
vals[2] = len(ramdisk)
vals[4] = 0
vals[8] = 0

sha = hashlib.sha1()
sha.update(kernel)
sha.update(struct.pack("<I", len(kernel)))
sha.update(ramdisk)
sha.update(struct.pack("<I", len(ramdisk)))
sha.update(b"")
sha.update(struct.pack("<I", 0))
digest = sha.digest() + b"\x00" * 12

hdr = bytearray(orig_hdr)
hdr[8:48] = struct.pack("<10I", *vals)
hdr[576:608] = digest

def pad_page(b, p):
    rem = len(b) % p
    return b + (b"\x00" * (p - rem) if rem else b"")

out_data = bytes(hdr) + pad_page(kernel, page_size) + pad_page(ramdisk, page_size)
open(out_boot, "wb").write(out_data)
print(f"Built {out_boot}: total={len(out_data)} bytes, kernel={len(kernel)}, ramdisk={len(ramdisk)}")
