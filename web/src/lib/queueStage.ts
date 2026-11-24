import type { PendingExperiment, QueueStage } from '../types';

// A row without a stage comes from an older backend: treat it as unapproved, so it cannot be armed.
export const stageOf = (exp: PendingExperiment): QueueStage => (exp.queue === 'queued' ? 'queued' : 'approval');
export const inStage = (rows: PendingExperiment[], stage: QueueStage) => rows.filter(exp => stageOf(exp) === stage);
