from a8power import info, sysio

RAPL = "sys/class/powercap/intel-rapl:0:0"


def test_cpu_power_from_rapl_delta(dev, monkeypatch):
    info._rapl_last = None
    t = [100.0]
    monkeypatch.setattr(sysio, "clocks", lambda: (t[0], t[0]))
    dev.put(f"{RAPL}/max_energy_range_uj", 1_000_000_000)
    dev.put(f"{RAPL}/energy_uj", 5_000_000)
    assert info.cpu_power() is None  # first read has no delta
    t[0] = 102.0
    dev.put(f"{RAPL}/energy_uj", 25_000_000)
    assert info.cpu_power() == 10.0
    t[0] = 104.0
    dev.put(f"{RAPL}/energy_uj", 999_000_000)
    info.cpu_power()
    t[0] = 106.0
    dev.put(f"{RAPL}/energy_uj", 4_000_000)  # wrapped: 1 J to the top + 4 J over 2 s
    assert info.cpu_power() == 2.5


def test_cpu_power_without_rapl(dev):
    info._rapl_last = None
    assert info.cpu_power() is None


def test_cpu_clocks_average_and_max(dev):
    for n, khz in enumerate((2_000_000, 1_000_000, 3_000_000)):
        dev.put(f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_cur_freq", khz)
    dev.put("sys/devices/system/cpu/cpufreq/policy0/x", 1)  # not a cpuN entry
    assert info.cpu_clocks() == (2000, 3000)


def test_cpu_clocks_none(dev):
    assert info.cpu_clocks() is None
