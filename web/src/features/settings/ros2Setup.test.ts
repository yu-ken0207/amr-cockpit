import { describe, expect, it } from "vitest";
import { actions, bodyOf, cameraInfoFor, ofType } from "./ros2Setup";

const topics = [
  { name: "/scan", type: "sensor_msgs/msg/LaserScan" },
  { name: "/chassis/odom", type: "nav_msgs/msg/Odometry" },
  { name: "/front/left/image_raw", type: "sensor_msgs/msg/Image" },
  { name: "/front/left/image_raw/compressed", type: "sensor_msgs/msg/CompressedImage" },
  { name: "/front/left/camera_info", type: "sensor_msgs/msg/CameraInfo" },
  { name: "/navigate_to_pose/_action/feedback", type: "nav2_msgs/action/NavigateToPose_FeedbackMessage" },
  { name: "/navigate_to_pose/_action/status", type: "action_msgs/msg/GoalStatusArray" },
];

describe("reading a ROS 2 robot's topics", () => {
  it("lists topics by type and actions by their feedback topic", () => {
    expect(ofType(topics, ["sensor_msgs/msg/LaserScan"])).toEqual(["/scan"]);
    expect(actions(topics, "nav2_msgs/action/NavigateToPose")).toEqual(["/navigate_to_pose"]);
  });

  it("finds the camera info beside an image, compressed or not", () => {
    expect(cameraInfoFor(topics, "/front/left/image_raw")).toBe("/front/left/camera_info");
    expect(cameraInfoFor(topics, "/front/left/image_raw/compressed")).toBe("/front/left/camera_info");
    expect(cameraInfoFor(topics, "/back/image")).toBeNull();
  });

  it("makes a body from a preset or from its measures", () => {
    expect(bodyOf("turtlebot4", { front: 1, rear: 1, width: 1 })).toEqual([-0.17, 0.17, -0.17, 0.17]);
    expect(bodyOf("custom", { front: 0.4, rear: 0.2, width: 0.5 })).toEqual([-0.2, 0.4, -0.25, 0.25]);
  });
});
