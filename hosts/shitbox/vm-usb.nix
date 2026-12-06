# USB devices the numpad passes to the gaming VM. vfio.nix gives them to the
# VM's user; home/remapper.nix hot-plugs them.
[
  # 8BitDo: the product id changes with the controller's mode.
  {
    vendor = "2dc8";
    product = "301c";
  }
  {
    vendor = "2dc8";
    product = "310a";
  }
  {
    vendor = "2dc8";
    product = "310c";
  }
  # Glorious Model D: QEMU's emulated USB mouse is polled every 8 ms,
  # passthrough keeps its own 1000 Hz.
  {
    vendor = "258a";
    product = "0033";
  }
]
