# Roadmap

What comes next, roughly in order. Each item is something people operating robots remotely ask for, and each fits what AMR Cockpit is for: driving and running robots from the browser, including when nobody is on site.

| | Feature | Why |
|---|---|---|
| 1 | **Click on the windshield to go there.** Click a spot on the floor in the camera view; the robot drives there along a route that avoids keep-out zones. | The most direct way to say "go there", and it keeps the driving feel. |
| 2 | **Missions and schedules.** Several stops in order, with a photo at each; run at set times or on a loop; skip given days. | Patrols without someone at the keyboard. |
| 3 | **Inspection history.** Photos of the same spot over time, side by side, with changes flagged. | Turns evidence photos into something you can compare. |
| 4 | **WebRTC video.** | Lower latency and bandwidth than MJPEG, and works across the internet without a VPN. |
| 5 | **Several robots on one map.** | One site often has more than one robot. |
| 6 | **Health history.** Battery, errors and uptime over time. | Finding recurring problems, measuring availability. |
| 7 | **Record and replay a drive.** Cameras, map position and commands on one timeline. | Reviewing incidents afterwards. |
| 8 | **Phone and tablet layout** with touch driving. | Staff on site use what they carry. |
| 9 | **Gamepad driving.** | Finer speed and steering than keys. |
| 10 | **Accounts, roles and notifications** (for example webhooks to chat tools). | Needed once teams and companies use it. |

Also planned:

- **ROS 2 / Nav2 adapter**, the second robot type after Kachaka.
- **Kachaka: match commanded and measured speed in manual driving.** The measured speed is about half the commanded one at low speeds.

Not planned: a web terminal, parameter editing and topic inspection. Those are developer tools, and dedicated visualization tools already do them well.
