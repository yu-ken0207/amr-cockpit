# AMR Cockpit

**Drive your robot like a car, from any browser. After hours, it keeps watch for you.**

![AMR Cockpit: driving, the night watch, a patrol and the assistant](https://raw.githubusercontent.com/yu-ken0207/amr-cockpit/main/docs/images/demo.gif)

The page people open to use a mobile robot day to day: the front camera as the windshield with the way ahead painted on the floor, keep-out zones that hold, and an emergency stop anyone watching can press. Patrols run on a schedule and mark what changed since last time. After hours the robot walks the place, and tells you in one sentence, with a photo, when it finds somebody, smoke, or somebody lying on the floor. Photos are judged by a model on your own network.

Works with **Kachaka**, **ROS 2 + Nav2**, a **built-in simulated robot**, and your own robot through one adapter class.

## Try it

```bash
pipx install amr-cockpit
amr-cockpit
```

Open http://localhost:8960, press **Leave the dock**, then **Drive**, and use W/A/S/D. To drive your own robot, press **Connect your robot**: it finds a Kachaka on the network (install `amr-cockpit[kachaka]`) or reads a ROS 2 robot's topics.

Or with Docker: `docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit`

Full documentation, features and configuration: **https://github.com/yu-ken0207/amr-cockpit**
