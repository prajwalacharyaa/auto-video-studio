// The video to render is chosen at build time: scripts/pick.sh writes src/current.ts (default: the bridge example).
import React from "react";
import { Composition } from "remotion";
import { Short, TOTAL, FPS } from "./current";

export const Root: React.FC = () => (
  <Composition id="Short" component={Short} durationInFrames={TOTAL} fps={FPS} width={1080} height={1920} />
);
