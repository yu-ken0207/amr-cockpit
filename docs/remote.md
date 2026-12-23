# From outside, without a VPN

The cockpit is meant for the robot's own network. To drive or watch from somewhere else without setting up a VPN, two pieces help:

- a **Cloudflare Tunnel**, so the page opens from anywhere at an https:// address;
- **STUN and TURN servers**, so the cameras can come over WebRTC across routers instead of the heavier MJPEG stream.

Whoever comes from outside always signs in. Make an account first ([Accounts and roles](accounts.md)), or sign the phone in with its QR code while it is still on the office network (Settings › Open on a phone, **Outside**).

## The tunnel

Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) on the machine the cockpit runs on, then start it with `--tunnel`:

```bash
amr-cockpit --tunnel
```

cloudflared connects out to Cloudflare, so nothing on the router has to change. No Cloudflare account is needed: the address, `https://<four words>.trycloudflare.com`, is printed when it is up and shown under Settings › Open on a phone. It is a new one each time the cockpit starts, so phones signed in at the old one sign in again. If cloudflared stops, the cockpit starts it again.

The same in the config file:

```toml
[tunnel]
enabled = true
```

### A fixed address

With a Cloudflare account and a domain on it, make a tunnel in the Cloudflare dashboard (Zero Trust › Networks › Tunnels) with a public hostname pointing at `http://localhost:8960`, and copy its token:

```toml
[tunnel]
enabled = true
token = ""                              # paste the tunnel's token; it is passed to cloudflared out of sight of other users
url = "https://cockpit.example.com"     # the public hostname you gave it
```

The address then stays the same, and Cloudflare Access can be put in front of it as a second sign-in.

### Who counts as outside

cloudflared asks from this machine, which needs no sign-in by default. So every request carrying Cloudflare's headers (`Cf-Ray`, `Cf-Connecting-Ip`) is taken as coming from the address Cloudflare names, never from here, and has to sign in, whatever `allow_networks` says. The same holds when you run cloudflared yourself instead of `--tunnel`.

## Video across routers

Through the tunnel the cameras come as MJPEG, a picture at a time: it works everywhere, but needs more bandwidth. WebRTC sends far less, but the phone and this machine have to reach each other. On the same network or a VPN they do. Across the internet they need help:

- a **STUN** server tells each end the address the internet sees it at, which gets through most home and office routers;
- a **TURN** server relays the video where even that fails (some mobile networks and strict firewalls).

```toml
[webrtc]
ice_servers = [
  { urls = "stun:stun.cloudflare.com:3478" },
  # { urls = "turn:turn.example.com:3478", username = "cockpit", credential = "..." },
]
```

None is set by default, so nothing is asked of any outside server. The page uses the same servers as the cockpit, so a TURN password is seen by everyone who can open the page: use one made for this. WebRTC needs `pip install 'amr-cockpit[webrtc]'`, and each browser chooses it under Settings › Appearance and language. When it cannot connect within 8 seconds, the page says so and uses MJPEG.

## On a slow link

MJPEG over a slow link (a phone on mobile data, a VPN through a relay) is kept from falling behind: the page says which frames have come, and the cockpit sends the next only while two at most are on the way, skipping the ones that came meanwhile. When a frame takes longer than 0.6 s to get there, the cameras come at half the size and lower quality, and back at full size once the link is quick enough again. The picture then has fewer frames a second, but they are recent.

The robot's state (where it is, the lidar points, the battery) is held back the same way: the page says which state messages have come, and on a link too slow for ten a second it gets the newest one instead of a queue of old ones. Over a link of 8 kB/s the state a page showed was 17 s old after half a minute before this, and stays under 1 s now. A program of your own on `/ws` that never says gets every state message, as before.

The top bar says how old the picture on this page is, frames held up on the way included; past one second it shows in red.

### Measuring it

`tools/slow_link/` holds what these numbers were measured with, to measure again after changing how the cockpit sends: a proxy that makes a slow link on this machine, and two readers that print how old the frames and the state are when they arrive. Run them on the cockpit's machine, so the clocks agree:

```
python tools/slow_link/proxy.py --to 8960 --listen 8974 --rate 8000      # 8 kB/s to the page, 50 ms each way
python tools/slow_link/state_age.py ws://127.0.0.1:8974/ws               # add --silent to see it without pacing
python tools/slow_link/frame_age.py http://127.0.0.1:8974/stream/front --pace t1   # without --pace: an <img>
```

Or open http://127.0.0.1:8974 in a browser and watch the top bar. A page open on the robot keeps its sensors awake: close it afterwards.

## In Docker

The image has no cloudflared. Run it next to the cockpit, for example `cloudflare/cloudflared tunnel --url http://cockpit:8960` in the same Compose project; requests from it are treated as outside as above.
