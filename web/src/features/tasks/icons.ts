// Material Design Icons (@mdi/js, Apache-2.0)
import {
  mdiAccountArrowRightOutline, mdiAlertOutline, mdiBullhornOutline, mdiCameraOutline, mdiEyeOutline, mdiImageOutline, mdiMagnify,
  mdiPackageVariantClosed, mdiRepeat, mdiRoutes, mdiRobotHappyOutline, mdiShieldSearch, mdiSteering, mdiWalk,
} from "@mdi/js";
import type { UiKey } from "../../i18n";

/** The icon of each task and kind of record, by the name it goes by. */
export const ICONS: Partial<Record<UiKey, string>> = {
  "chip.patrol": mdiRoutes, "chip.sentry": mdiShieldSearch, "chip.guard": mdiEyeOutline, "chip.find": mdiMagnify,
  "chip.shelf": mdiPackageVariantClosed, "chip.guide": mdiAccountArrowRightOutline, "chip.follow": mdiWalk,
  "chip.cute": mdiRobotHappyOutline, "chip.talk": mdiBullhornOutline, "chip.photos": mdiImageOutline, "nav.drive": mdiSteering,
  "patrol.tab.capture": mdiCameraOutline, "incident.title": mdiAlertOutline, "tasks.order": mdiRepeat,
};

/** What starts by itself (UpcomingItem.kind), by the name of its task. */
export const NAME_OF = { patrol: "chip.patrol", sentry: "chip.sentry", capture: "patrol.tab.capture", order: "tasks.order" } as const;
