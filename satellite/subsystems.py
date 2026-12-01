"""Satellite subsystem simulation: battery, thermal, solar, power rails, modes."""
import math, time

MODE_NOMINAL   = 0
MODE_SAFE      = 1
MODE_EMERGENCY = 2

class Subsystems:
    def __init__(self, name: str, battery_start: float = 85.0):
        self.name           = name
        self.mode           = MODE_NOMINAL
        self.battery_soc    = battery_start       # %
        self.temperature    = 20.0                # °C
        self.in_sunlight    = True
        self.solar_deployed = True
        self.solar_power    = 0.0                 # W
        self.bus_current    = 5.2                 # A
        self.flags          = 0x00
        self._rails         = [True, True, True]  # 3 power rails
        self._last_t        = time.time()
        self._mode_forced   = False   # True when mode was set by TC command
        self._safe_disabled = False   # True when DISABLE_SAFE_MODE received

    # ── Properties ────────────────────────────────────────────────
    @property
    def battery_voltage(self) -> float:
        soc = self.battery_soc / 100.0
        return 28.0 * (0.80 + 0.20 * soc)     # 22.4V – 28.0V range

    @property
    def bus_voltage(self) -> float:
        return self.battery_voltage * 0.95 if any(self._rails) else 0.0

    # ── Update (call every TM cycle) ──────────────────────────────
    def update(self, in_sunlight: bool, lat: float = 0.0):
        now = time.time()
        dt  = min(now - self._last_t, 5.0)       # cap at 5 s to avoid jumps
        self._last_t  = now
        self.in_sunlight = in_sunlight

        # Solar power
        sun_factor       = abs(math.cos(math.radians(lat))) if in_sunlight and self.solar_deployed else 0.0
        self.solar_power = round(180.0 * sun_factor, 1)

        # Battery — drain faster when rails are cut (0.5%/s per dead rail)
        dead_rails = sum(1 for r in self._rails if not r)
        if in_sunlight and self.solar_deployed and dead_rails == 0:
            self.battery_soc = min(100.0, self.battery_soc + 0.015 * dt)
        else:
            drain = 0.008 + dead_rails * 0.5   # fast drain when rails off
            self.battery_soc = max(0.0, self.battery_soc - drain * dt)

        # Temperature drift — heat up faster when cooling rail is cut
        target_t      = 22.0 if in_sunlight else -10.0
        if dead_rails > 0:
            target_t += dead_rails * 15.0      # thermal runaway when rails cut
        self.temperature += (target_t - self.temperature) * 0.002 * dt
        self.temperature  = round(self.temperature, 2)

        # Mode transitions — only auto-transition if mode was NOT forced by TC
        if self.battery_soc < 5.0:
            self.mode = MODE_EMERGENCY          # critical override always applies
            self._mode_forced = False
        elif self.battery_soc < 20.0 and not self._mode_forced:
            self.mode = MODE_SAFE
        elif (self.mode != MODE_NOMINAL and not self._mode_forced
              and not self._safe_disabled and self.battery_soc > 30.0):
            self.mode = MODE_NOMINAL

        # Bus current varies with active rails
        self.bus_current = round(2.0 + sum(self._rails) * 1.5, 3)

        # Flags
        f = 0
        if not self.solar_deployed:              f |= 0x01
        if not in_sunlight:                      f |= 0x02
        if self.mode == MODE_SAFE:               f |= 0x04
        if self.mode == MODE_EMERGENCY:          f |= 0x08
        if not all(self._rails):                 f |= 0x10
        self.flags = f

    def to_dict(self) -> dict:
        return {
            "mode":             self.mode,
            "battery_soc":      round(self.battery_soc, 1),
            "battery_voltage":  round(self.battery_voltage, 3),
            "temperature":      round(self.temperature, 1),
            "bus_voltage":      round(self.bus_voltage, 3),
            "bus_current":      round(self.bus_current, 3),
            "solar_power":      self.solar_power,
            "in_sunlight":      self.in_sunlight,
            "solar_deployed":   self.solar_deployed,
            "power_rails":      self._rails[:],
            "flags":            self.flags,
        }

    # ── Command Handlers ──────────────────────────────────────────
    def cmd_switch_power(self, rail: int, state: int) -> bool:
        if 0 <= rail < len(self._rails):
            self._rails[rail] = bool(state)
            return True
        return False

    def cmd_set_mode(self, mode: int) -> bool:
        if 0 <= mode <= 2:
            self.mode = mode
            self._mode_forced = True   # lock mode until battery forces a change
            return True
        return False

    def cmd_reset(self) -> bool:
        self.mode           = MODE_NOMINAL
        self.flags          = 0
        self._rails         = [True, True, True]
        self._mode_forced   = False
        self._safe_disabled = False
        self.battery_soc    = 87.0   # restore to nominal charge
        self.temperature    = 20.0
        return True

    def cmd_disable_safe_mode(self) -> bool:
        self._safe_disabled = True
        if self.mode == MODE_SAFE:
            self.mode = MODE_NOMINAL
            self._mode_forced = True
        return True
