# Device compatibility

| Device | Status |
|---|---|
| Xiaomi Smart Band 10 (HR broadcast enabled) | Shipped: `MiBand10Adapter` |
| Other devices with HR broadcast (e.g., some Amazfit, Garmin, Polar, Coros models) | Supported by subclassing `BleHeartRateAdapter`; unverified |
| BLE chest straps (standard Heart Rate Service) | Supported by subclassing `BleHeartRateAdapter`; unverified |
| BLE blood-pressure cuffs (standard Blood Pressure Service `0x1810`) | Supported via `BloodPressureBleAdapter` (composes the shared `BleConnection` lifecycle); unverified against specific devices |
| BLE pulse oximeters (standard Pulse Oximeter Service `0x1822`) | Supported via `PulseOximeterBleAdapter` (composes the shared `BleConnection` lifecycle); unverified against specific devices |
| BLE thermometers (standard Health Thermometer Service `0x1809`) | Supported via `HealthThermometerBleAdapter` (composes the shared `BleConnection` lifecycle); unverified against specific devices |
| BLE weight scales (standard Weight Scale Service `0x181D`) | Supported via `WeightScaleBleAdapter` (composes the shared `BleConnection` lifecycle); unverified against specific devices |
| Consumer body-composition scales using proprietary BLE (e.g. RENPHO Elis 1 and similar bioimpedance scales) | Not supported here: they do not expose the standard Weight Scale Service. Their route is the phase-3 phone-aggregator path (vendor app → Health Connect / Apple Health → aggregator adapter); see `docs/roadmap.md` |
| Apple Watch, Oura, most Wear OS watches | Not supported: no native open real-time channel |

Please report devices you've tested, or contribute your adapter, via an issue.

**Known limitations of the standard channel:** it streams live data only (no stored history), provides device-computed beats per minute rather than raw PPG, may require an active workout mode on some devices, and is unauthenticated at the Bluetooth level (see [Bluetooth link security](#bluetooth-link-security) and [Security](../README.md#security--privacy)).

## Bluetooth link security

What each standard profile requires before a measurement can be read, from its
Security Considerations section (read 2026-12-02, #68). LE Security Mode 1 Level 2
is encryption with **unauthenticated** pairing ("Just Works"): the link is
encrypted, but pairing does not check which device is on the other end. Level 3
adds authenticated pairing. These are what a conforming device must do; a
device may not follow its profile.

| Profile | Bonding (Sensor) | Measurement characteristics |
|---|---|---|
| Heart Rate Profile v1.0 (2011-07-12), §6.1 | "may bond with the Collector" | Mode 1, Level 2 or 3 only when bonded; readable without pairing otherwise |
| Blood Pressure Profile v1.1.1 (2022-01-18), §6.1 | "should bond with the Collector" | "shall be set to Security Mode 1 and either Security Level 2 or 3" |
| Health Thermometer Profile v1.0 (2011-05-24), §6.1 | "should bond with the Collector" | "shall be set to Security Mode 1 and either Security Level 2 or 3" |
| Pulse Oximeter Profile v1.0.1 (2022-01-18), §7.1 | "shall bond with the Collector" | "shall be set to Security Mode 1 and Security Level 2 or higher" |
| Weight Scale Profile v1.0.0 (2014-10-21), §6.1 | the Collector "shall bond with the Weight Scale" (§5) | "shall be set to LE Security Mode 1 and Security Level 2 or higher" |

So a heart-rate device in broadcast mode can be read by any nearby receiver, and
the other four encrypt their readings, but at Level 2 pairing is not protected
against an attacker nearby while the device pairs. `BleConnection` does not
pair or set a security level itself.

Sources (Bluetooth SIG):

- Heart Rate Profile v1.0: <https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/HRP_v1.0/out/en/index-en.html>
- Blood Pressure Profile v1.1.1: <https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/BLP_v1.1.1/out/en/index-en.html>
- Health Thermometer Profile v1.0: <https://www.bluetooth.com/specifications/specs/health-thermometer-profile-1-0/>
- Pulse Oximeter Profile v1.0.1: <https://www.bluetooth.com/specifications/specs/pulse-oximeter-profile-1-0-1/>
- Weight Scale Profile v1.0: <https://www.bluetooth.com/specifications/specs/weight-scale-profile-1-0/>

## Troubleshooting: the device is not found

While no device is connected, the service keeps looking and says why each attempt failed, in the terminal and under the status line at the top of the dashboard. The messages and what to do:

| Message | What to check |
|---|---|
| `found '<name>' … but none matched (VOF_DEVICE_NAME is '<value>' …)` | `VOF_DEVICE_NAME` must be part of the device's advertised name (any case), such as `Smart Band 10`. The message lists the names that were seen. Leave it empty to take the first matching device. |
| `no device with service 0x180D found; check that it is on, in range and broadcasting …` | Nothing nearby is advertising the service. See below. |

When nothing is advertising:

1. **Switch the device's broadcast off and on again.** A Xiaomi Smart Band 10 was seen to stop advertising while its heart-rate broadcast setting still showed as on, with a charged battery; turning the setting off and on brought it back within seconds (observed 2026-10-07).
2. **Charge it.** A band at a few percent battery may stop broadcasting.
3. **Free it from the phone.** If the vendor app keeps the device connected, switch the phone's Bluetooth off for a minute.
4. **Check what the computer sees.** On Linux, `bluetoothctl --timeout 15 scan on` lists advertising devices, and `bluetoothctl info <address>` shows whether a known device is paired or connected. A device that is already connected to this computer does not advertise; the service finds and uses it anyway (Linux only).

The service does not need a restart: it connects within about 30 seconds of the device reappearing.
