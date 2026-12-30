import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { z } from "zod";

export const BrainStatusSchema = z.object({
  running: z.boolean(),
  port: z.number().int().min(1).max(65535),
  provider: z.string(),
  verifiedOwner: z.boolean(),
});

export const ProviderStatusSchema = z.object({
  id: z.string(),
  label: z.string(),
  envVar: z.string(),
  defaultModel: z.string(),
  requiresKey: z.boolean(),
  configured: z.boolean(),
});

export const BootstrapSnapshotSchema = z.object({
  brain: BrainStatusSchema,
  providers: z.array(ProviderStatusSchema),
  driveConsentAccepted: z.boolean(),
  screenConsentedProviders: z.array(z.string()),
});

export const TaskLogEventSchema = z.object({
  stream: z.enum(["stdout", "stderr"]),
  line: z.string(),
});

export const TaskFinishedEventSchema = z.object({
  ok: z.boolean(),
  exitCode: z.number().int(),
});

export type BrainStatus = z.infer<typeof BrainStatusSchema>;
export type ProviderStatus = z.infer<typeof ProviderStatusSchema>;
export type BootstrapSnapshot = z.infer<typeof BootstrapSnapshotSchema>;
export type TaskLogEvent = z.infer<typeof TaskLogEventSchema>;
export type TaskFinishedEvent = z.infer<typeof TaskFinishedEventSchema>;
export type ExecutionMode = "dry-run" | "guide" | "background" | "drive";

export interface TaskRequestPayload {
  prompt: string;
  mode: ExecutionMode;
  privateApp: string | null;
  useFakeScreen: boolean;
}

export async function getBootstrap(): Promise<BootstrapSnapshot> {
  const raw = await invoke<unknown>("get_bootstrap");
  return BootstrapSnapshotSchema.parse(raw);
}

export async function saveApiKey(providerId: string, apiKey: string): Promise<ProviderStatus[]> {
  const raw = await invoke<unknown>("save_api_key", { providerId, apiKey });
  return z.array(ProviderStatusSchema).parse(raw);
}

export async function removeApiKey(providerId: string): Promise<ProviderStatus[]> {
  const raw = await invoke<unknown>("remove_api_key", { providerId });
  return z.array(ProviderStatusSchema).parse(raw);
}

export async function startBrain(providerId: string): Promise<BrainStatus> {
  const raw = await invoke<unknown>("start_brain", { providerId });
  return BrainStatusSchema.parse(raw);
}

export async function stopBrain(): Promise<BrainStatus> {
  const raw = await invoke<unknown>("stop_brain");
  return BrainStatusSchema.parse(raw);
}

export async function acceptDriveConsent(accepted: boolean): Promise<boolean> {
  const raw = await invoke<unknown>("accept_drive_consent", { accepted });
  return z.boolean().parse(raw);
}

export async function acceptScreenConsent(providerId: string, accepted: boolean): Promise<string[]> {
  const raw = await invoke<unknown>("accept_screen_consent", { providerId, accepted });
  return z.array(z.string()).parse(raw);
}

export async function runTask(request: TaskRequestPayload): Promise<void> {
  await invoke("run_task", { request });
}

export async function emergencyStop(): Promise<boolean> {
  const raw = await invoke<unknown>("emergency_stop");
  return z.boolean().parse(raw);
}

export function onTaskLog(cb: (event: TaskLogEvent) => void): Promise<UnlistenFn> {
  return listen<unknown>("task-log", (e) => {
    const parsed = TaskLogEventSchema.safeParse(e.payload);
    if (parsed.success) {
      cb(parsed.data);
    }
  });
}

export function onTaskFinished(cb: (event: TaskFinishedEvent) => void): Promise<UnlistenFn> {
  return listen<unknown>("task-finished", (e) => {
    const parsed = TaskFinishedEventSchema.safeParse(e.payload);
    if (parsed.success) {
      cb(parsed.data);
    }
  });
}
