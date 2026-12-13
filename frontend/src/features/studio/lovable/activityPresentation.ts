import { BookOpen, CheckCircle2, Circle, FileText, Headphones, Mic, Music, PenLine, PlayCircle, Timer, ClipboardCheck } from "lucide-react";
import type { ActivityType } from "./model";


export const activityMeta: Record<ActivityType, { label: string; icon: typeof BookOpen; tone: string; ink: string }> = {
  other: { label: "Activity", icon: FileText, tone: "bg-sage", ink: "text-primary" },
  video: { label: "Video", icon: PlayCircle, tone: "bg-info", ink: "text-info-ink" },
  podcast: { label: "Podcast", icon: Headphones, tone: "bg-audio", ink: "text-audio-ink" },
  narrated: { label: "Narrated lesson", icon: Mic, tone: "bg-audio", ink: "text-audio-ink" },
  reading: { label: "Reading", icon: BookOpen, tone: "bg-reading", ink: "text-reading-ink" },
  slides: { label: "PowerPoint presentation", icon: FileText, tone: "bg-reading", ink: "text-reading-ink" },
  quiz: { label: "Quiz", icon: ClipboardCheck, tone: "bg-quiz", ink: "text-quiz-ink" },
  reflection: { label: "Reflection", icon: PenLine, tone: "bg-reflect", ink: "text-reflect-ink" },
};

export const resourceIcons = { song: Music, podcast: Headphones, book: BookOpen, pdf: FileText };

export function fmtClock(sec: number) {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

