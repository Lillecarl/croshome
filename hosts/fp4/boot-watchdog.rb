# Arms the hardware watchdog just before switch_root (croshome#20).
# A close without the magic "V" leaves it running with nothing to feed
# it, so systemd must open it within its 30 s timeout: it does, through
# RuntimeWatchdogSec in hosts/fp4/default.nix.
class Tasks::BootWatchdog < SingletonTask
  DEVICE = "/dev/watchdog0"

  def initialize()
    add_dependency(:Target, :SwitchRoot)
    # The scheduler orders runnable tasks by name only, and switch_root
    # never returns.
    Tasks::SwitchRoot.instance.add_dependency(:Task, self)
  end

  def run()
    # Stage-0, and a stage-1 that was not kexec'd, show the 15 s
    # generation menu after this task.
    unless STAGE == 1 && File.read("/proc/cmdline").split.include?("mobile-nixos.kexec=yes")
      log("Boot watchdog: not armed outside a kexec'd stage-1")
      return
    end
    # Any open starts it. Not "w": O_CREAT would leave a plain file in
    # /dev if the driver had not probed, and systemd could not open the
    # device after it.
    File.open(DEVICE, "r") {}
    log("Boot watchdog: armed #{DEVICE}")
  rescue => error
    log("Boot watchdog: not armed: #{error.inspect}")
  end
end
