# AMR Cockpit

**Drive your robot like a car, from any browser.**

![AMR Cockpit: driving and a patrol](https://raw.githubusercontent.com/yu-ken0207/amr-cockpit/main/docs/images/demo.gif)

A browser console for mobile robots: the front camera as the windshield with the way ahead painted on the floor, keep-out zones that hold, an emergency stop anyone watching can press, and patrols that run on a schedule with a photo at every stop.

Works with **Kachaka**, **ROS 2 + Nav2**, a **built-in simulated robot**, and your own robot through one adapter class.

## Try it

```bash
pipx install amr-cockpit
amr-cockpit
```

Open http://localhost:8960, press **Leave the dock**, and drive with W/A/S/D. To drive your own robot, press **Connect your robot**: it finds a Kachaka on the network (install `amr-cockpit[kachaka]`) or reads a ROS 2 robot's topics.

Or with Docker: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

Full documentation, features and configuration: **https://github.com/yu-ken0207/amr-cockpit**
