import { z } from 'zod';

// The web's Content-Security-Policy has no 'unsafe-eval', so Zod 4's compiled parsers can
// never run there; jitless also stops the `new Function` probe the policy would report.
z.config({ jitless: true });

// Zod 4 (Decision #438): ids are `z.guid()`, any 8-4-4-4-12 hex id, which is what Zod 3's
// `.uuid()` accepted; Zod 4's `z.uuid()` also demands RFC 9562 version and variant bits.
export const roleSchema = z.enum(['admin', 'player']);
export const isoDateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
// Zod 4 needs the seconds and an HH:MM offset, where Zod 3 let both go. The API writes
// every timestamp with Python's isoformat(), which always carries both.
export const isoDateTimeSchema = z.iso.datetime({ offset: true });
export const jsonObjectSchema = z.record(z.string(), z.unknown());

export const profileSchema = z.object({
  id: z.guid(),
  displayName: z.string().min(1),
  role: roleSchema,
  timezone: z.string().min(1),
  garminUserProfilePk: z.number().int().nullable().optional(),
  hiveHomeId: z.string().nullable().optional(),
  latitude: z.number().nullable().optional(),
  longitude: z.number().nullable().optional(),
});

export const dailyMetricSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  calendarDate: isoDateSchema,
  recordedAtUtc: isoDateTimeSchema.nullable().optional(),
  readinessScore: z.number().int().nullable().optional(),
  readinessLevel: z.string().nullable().optional(),
  readinessSleepScore: z.number().int().nullable().optional(),
  recoveryTimeMin: z.number().int().nullable().optional(),
  acuteLoad: z.number().nullable().optional(),
  trainingStatus: z.string().nullable().optional(),
  hrvLastNightAvgMs: z.number().int().nullable().optional(),
  hrvWeeklyAvgMs: z.number().int().nullable().optional(),
  hrvStatus: z.string().nullable().optional(),
  hrvBaselineLowMs: z.number().int().nullable().optional(),
  hrvBaselineHighMs: z.number().int().nullable().optional(),
  restingHeartRateBpm: z.number().int().nullable().optional(),
  stressAvg: z.number().nullable().optional(),
  bodyBatteryCharged: z.number().int().nullable().optional(),
  bodyBatteryDrained: z.number().int().nullable().optional(),
  bodyBatteryEnd: z.number().int().nullable().optional(),
  weightKg: z.number().nullable().optional(),
  vo2max: z.number().nullable().optional(),
});

export const sleepSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  calendarDate: isoDateSchema,
  sleepStartUtc: isoDateTimeSchema.nullable().optional(),
  sleepEndUtc: isoDateTimeSchema.nullable().optional(),
  score: z.number().int().nullable().optional(),
  ageAdjustedScore: z.number().int().nullable().optional(),
  qualifier: z.string().nullable().optional(),
  durationSec: z.number().int().nullable().optional(),
  deepSleepSec: z.number().int().nullable().optional(),
  lightSleepSec: z.number().int().nullable().optional(),
  remSleepSec: z.number().int().nullable().optional(),
  awakeSleepSec: z.number().int().nullable().optional(),
  unmeasurableSleepSec: z.number().int().nullable().optional(),
  averageSpo2Pct: z.number().nullable().optional(),
  lowestSpo2Pct: z.number().nullable().optional(),
  averageRespiration: z.number().nullable().optional(),
  restingHeartRateBpm: z.number().int().nullable().optional(),
  avgOvernightHrvMs: z.number().int().nullable().optional(),
  hrvStatus: z.string().nullable().optional(),
  avgSleepStress: z.number().nullable().optional(),
  restlessMomentsCount: z.number().int().nullable().optional(),
  bodyBatteryChange: z.number().int().nullable().optional(),
  factorsJson: jsonObjectSchema.default({}),
});

export const activitySchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  garminActivityId: z.number().int(),
  garminActivityUuid: z.string().nullable().optional(),
  activityName: z.string().min(1),
  activityType: z.string().min(1),
  startUtc: isoDateTimeSchema,
  endUtc: isoDateTimeSchema.nullable().optional(),
  durationSec: z.number().nullable().optional(),
  elapsedDurationSec: z.number().nullable().optional(),
  movingDurationSec: z.number().nullable().optional(),
  distanceM: z.number().nullable().optional(),
  calories: z.number().nullable().optional(),
  avgHeartRateBpm: z.number().int().nullable().optional(),
  maxHeartRateBpm: z.number().int().nullable().optional(),
  avgPowerWatts: z.number().int().nullable().optional(),
  maxPowerWatts: z.number().int().nullable().optional(),
  normalizedPowerWatts: z.number().int().nullable().optional(),
  intensityFactor: z.number().nullable().optional(),
  trainingLoad: z.number().nullable().optional(),
  aerobicTrainingEffect: z.number().nullable().optional(),
  anaerobicTrainingEffect: z.number().nullable().optional(),
  avgCadenceRpm: z.number().nullable().optional(),
  maxCadenceRpm: z.number().nullable().optional(),
  avgRespiration: z.number().nullable().optional(),
  maxRespiration: z.number().nullable().optional(),
  minTemperatureC: z.number().nullable().optional(),
  maxTemperatureC: z.number().nullable().optional(),
  excludeFromRecovery: z.boolean().default(false),
  rawSummary: jsonObjectSchema.default({}),
});

export const activityTimeSeriesSchema = z.object({
  id: z.guid(),
  activityId: z.guid(),
  sampleIndex: z.number().int().nonnegative(),
  timestampUtc: isoDateTimeSchema.nullable().optional(),
  elapsedSec: z.number().nullable().optional(),
  movingDurationSec: z.number().nullable().optional(),
  distanceM: z.number().nullable().optional(),
  powerWatts: z.number().nullable().optional(),
  heartRateBpm: z.number().nullable().optional(),
  cadenceRpm: z.number().nullable().optional(),
  respiration: z.number().nullable().optional(),
  performanceCondition: z.number().nullable().optional(),
  availableStamina: z.number().nullable().optional(),
  potentialStamina: z.number().nullable().optional(),
  speedMps: z.number().nullable().optional(),
  airTemperatureC: z.number().nullable().optional(),
  rawMetrics: jsonObjectSchema.default({}),
});

export const temperatureReadingSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  source: z.literal('hive').or(z.string().min(1)),
  productId: z.string().nullable().optional(),
  deviceId: z.string().nullable().optional(),
  capturedAtUtc: isoDateTimeSchema,
  temperatureC: z.number(),
  targetTemperatureC: z.number().nullable().optional(),
  rawPayload: jsonObjectSchema.default({}),
});

export const weatherDailySchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  calendarDate: isoDateSchema,
  source: z.literal('open_meteo').or(z.string().min(1)),
  latitude: z.number(),
  longitude: z.number(),
  tempHighC: z.number().nullable().optional(),
  tempLowC: z.number().nullable().optional(),
  overnightLowC: z.number().nullable().optional(),
  overnightWindMaxMph: z.number().nullable().optional(),
  overnightWindGustMph: z.number().nullable().optional(),
  overnightWindDirectionDeg: z.number().min(0).max(360).nullable().optional(),
  overnightRelativeHumidityMeanPct: z.number().min(0).max(100).nullable().optional(),
  windMaxMph: z.number().nullable().optional(),
  windGustMph: z.number().nullable().optional(),
  precipitationMm: z.number().nullable().optional(),
  sunriseUtc: isoDateTimeSchema.nullable().optional(),
  sunsetUtc: isoDateTimeSchema.nullable().optional(),
  rawPayload: jsonObjectSchema.default({}),
});

export const sleepSetupSchema = z.object({
  beddingWeight: z.enum(['quilt', 'thin_cover', 'sheet']).nullable().optional(),
  windowCount: z.number().int().min(0).max(8).nullable().optional(),
  windowApertureCm: z.number().min(0).max(100).nullable().optional(),
  blindPosition: z
    .enum(['closed', 'at_windowsill', 'away_from_windowsill', 'open'])
    .nullable()
    .optional(),
  preCoolStartLocal: z
    .string()
    .regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/)
    .nullable()
    .optional(),
});

export const remInterventionResponseSchema = z.object({
  interventionId: z.string().min(1).max(80),
  status: z.enum(['applied', 'not_applied', 'unknown']),
});

export const remInterventionFeedbackSchema = z.object({
  periodLabel: z.string().regex(/^\d{4}-W\d{2}$/),
  responses: z.array(remInterventionResponseSchema).max(2).default([]),
});

// Batch 294: the morning check-in's "Any symptoms today?". Null or absent means he
// was not asked or did not answer, which is never read as 'none'.
export const symptomAnswerSchema = z.enum(['none', 'head_cold', 'fever_aches', 'chest_heart']);
export type SymptomAnswer = z.infer<typeof symptomAnswerSchema>;

// Batch 315: his one-tap answers to Home's chest or heart follow-up. Only "cleared" (gone,
// and he has spoken to his GP or 111) ends it; "still_there" sets the chest warning again.
export const chestFollowUpAnswerSchema = z.enum(['cleared', 'not_seen', 'still_there']);
export type ChestFollowUpAnswer = z.infer<typeof chestFollowUpAnswerSchema>;

// Batch 315: the follow-up a stored morning is in, while it is open. `answer` is his answer
// this morning (null while Home is still asking); `eases` says today's hard session is an
// easy ride because of it. A value added on the server first parses as no answer.
export const chestFollowUpSchema = z.object({
  reportedOn: isoDateSchema,
  reportedWeekday: z.string().min(1),
  answer: chestFollowUpAnswerSchema.nullable().optional().catch(null),
  eases: z.boolean().optional(),
});
export type ChestFollowUp = z.infer<typeof chestFollowUpSchema>;

// Batch 364: Home's fever follow-up, from the morning after a fever, aches or a chest
// infection until he says it has gone for a full day. Two answers: gone, or still there.
export const feverFollowUpAnswerSchema = z.enum(['cleared', 'still_there']);
export type FeverFollowUpAnswer = z.infer<typeof feverFollowUpAnswerSchema>;
export const feverFollowUpSchema = z.object({
  reportedOn: isoDateSchema,
  reportedWeekday: z.string().min(1),
  answer: feverFollowUpAnswerSchema.nullable().optional().catch(null),
  eases: z.boolean().optional(),
});
export type FeverFollowUp = z.infer<typeof feverFollowUpSchema>;

export const manualEntrySchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  plannedWorkoutId: z.guid().nullable().optional(),
  activityId: z.guid().nullable().optional(),
  plannedWorkoutVersion: z.number().int().nullable().optional(),
  entryDate: isoDateSchema,
  entryAtUtc: isoDateTimeSchema,
  bpSystolic: z.number().int().nullable().optional(),
  bpDiastolic: z.number().int().nullable().optional(),
  subjectiveScore: z.number().int().min(0).max(10).nullable().optional(),
  rpe: z.number().min(0).max(10).nullable().optional(),
  feel: z.string().nullable().optional(),
  adherenceStatus: z.enum(['completed', 'modified', 'skipped']).nullable().optional(),
  actualWorkoutJson: jsonObjectSchema.default({}),
  supplementsJson: jsonObjectSchema.default({}),
  foodJson: jsonObjectSchema.default({}),
  sleepSetupJson: sleepSetupSchema.optional(),
  remInterventionFeedbackJson: remInterventionFeedbackSchema.nullable().optional(),
  symptoms: symptomAnswerSchema.nullable().optional(),
  notes: z.string().nullable().optional(),
});

export const manualEntryInputSchema = z.object({
  bpSystolic: z.number().int().positive().nullable().optional(),
  bpDiastolic: z.number().int().positive().nullable().optional(),
  subjectiveScore: z.number().int().min(0).max(10).nullable().optional(),
  rpe: z.number().min(0).max(10).nullable().optional(),
  feel: z.string().max(80).nullable().optional(),
  supplementsJson: jsonObjectSchema.default({}),
  foodJson: jsonObjectSchema.default({}),
  sleepSetupJson: sleepSetupSchema.optional(),
  remInterventionFeedbackJson: remInterventionFeedbackSchema.optional(),
  symptoms: symptomAnswerSchema.optional(),
  notes: z.string().nullable().optional(),
  // Batch 320: did he follow last night's advice? Omitted when there was none.
  tonightAdviceFeedbackJson: z
    .object({
      givenOn: isoDateSchema,
      key: z.string().min(1).max(40),
      answer: z.enum(['followed', 'not_followed']),
    })
    .optional(),
});

export const adherenceStatusSchema = z.enum(['completed', 'modified', 'skipped']);

export const plannedWorkoutAdherenceInputSchema = z.object({
  status: adherenceStatusSchema,
  rpe: z.number().min(0).max(10).nullable().optional(),
  feel: z.string().max(80).nullable().optional(),
  notes: z.string().nullable().optional(),
  actualWorkoutJson: jsonObjectSchema.default({}),
});

export const postRideCheckInInputSchema = z.object({
  subjectiveScore: z.number().int().min(0).max(10).nullable().optional(),
  rpe: z.number().min(0).max(10).nullable().optional(),
  feel: z.string().max(80).nullable().optional(),
  notes: z.string().nullable().optional(),
});

export const planBlockSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  name: z.string().min(1),
  version: z.number().int().positive(),
  sequenceIndex: z.number().int().nullable().optional(),
  blockType: z.string().nullable().optional(),
  startDate: isoDateSchema,
  endDate: isoDateSchema,
  goalsJson: jsonObjectSchema.default({}),
  rawPlan: jsonObjectSchema.default({}),
});

export const plannedWorkoutStatusSchema = z.enum([
  'planned',
  'approved',
  'pushed',
  'completed',
  'skipped',
  'superseded',
]);

export const plannedWorkoutSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  planBlockId: z.guid().nullable().optional(),
  workoutDate: isoDateSchema,
  version: z.number().int().positive(),
  title: z.string().min(1),
  workoutType: z.string().min(1),
  status: plannedWorkoutStatusSchema,
  isActive: z.boolean(),
  plannedDurationMin: z.number().int().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  structuredWorkout: jsonObjectSchema.default({}),
  source: z.string().nullable().optional(),
});

export const analysisTypeSchema = z.enum([
  'morning',
  'post_workout',
  'post_flexibility',
  'post_walk',
  'weekly',
  'manual',
]);
export const verdictSchema = z.enum(['green', 'amber', 'red']).nullable();

export const analysisSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  activityId: z.guid().nullable().optional(),
  analysisType: analysisTypeSchema,
  subjectDate: isoDateSchema,
  generatedAtUtc: isoDateTimeSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  verdict: verdictSchema.optional(),
  contextPacket: jsonObjectSchema.default({}),
  outputMarkdown: z.string(),
  rawResponse: jsonObjectSchema.default({}),
});

export const experimentSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  title: z.string().min(1),
  hypothesis: z.string().min(1),
  status: z.enum(['active', 'paused', 'complete', 'abandoned']),
  startDate: isoDateSchema.nullable().optional(),
  endDate: isoDateSchema.nullable().optional(),
  successCriteriaJson: jsonObjectSchema.default({}),
  observationsJson: jsonObjectSchema.default({}),
});

// The sections Coach memory's two reads return: the API's `PUBLIC_KNOWLEDGE_BASE_SECTIONS`,
// one per section builder. A section missing here fails the whole parse and the page shows
// its error card, as `standing_habits` did from 28 Aug to 26 Oct (Decision #439), so
// `test_knowledge_base_section_parity.py` fails the moment the two lists differ.
export const knowledgeBaseSectionSchema = z.enum([
  'profile',
  'data_quality_rules',
  'age_adjustment',
  'sleep_protocol',
  'training_plan',
  'training_schedule',
  'active_hypotheses',
  'coaching_protocol',
  'learned_context',
  // Batch 231: habits he already keeps, so a lever he complies with is never issued.
  'standing_habits',
]);

export const knowledgeBaseSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  section: knowledgeBaseSectionSchema,
  version: z.number().int().positive(),
  isActive: z.boolean(),
  source: z.string().nullable().optional(),
  content: jsonObjectSchema.default({}),
  updatedByProfileId: z.guid().nullable().optional(),
});

export const apiErrorSchema = z.object({
  code: z.string().min(1),
  detail: z.string().min(1),
});

export const apiMetaSchema = z.object({
  generatedAtUtc: isoDateTimeSchema,
  seeded: z.boolean().optional(),
});

export const coachingStateSchema = z.object({
  knowledgeBaseSections: z.array(knowledgeBaseSchema),
  planBlocks: z.array(planBlockSchema),
  plannedWorkouts: z.array(plannedWorkoutSchema),
});

export const coachingStateEnvelopeSchema = z.object({
  data: coachingStateSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const conversationLearningKindSchema = z.enum([
  'fact',
  'preference',
  'terminology',
  'recurring_theme',
  // Batch 284: something Mark said that the app can test, not a memory.
  'experiment',
]);

export const conversationLearningEvidenceSchema = z.object({
  sourceId: z.string().min(1),
  sourceType: z.enum(['chat', 'checkin_note', 'correction']),
  sourceDate: isoDateSchema,
  analysisId: z.guid().nullable(),
  analysisType: z.string().nullable(),
  quote: z.string().min(1),
});

export const conversationLearningProposalSchema = z.object({
  id: z.guid(),
  kind: conversationLearningKindSchema,
  destination: z.enum(['learned_context', 'experiments']),
  statement: z.string().min(5).max(500),
  evidence: z.array(conversationLearningEvidenceSchema).min(1),
  // Batch 284: what a proposed experiment would compare; null for a memory.
  experiment: z
    .object({
      compare: z.string(),
      metric: z.string(),
      metricLabel: z.string(),
      higherIsBetter: z.boolean(),
      nightsPerGroup: z.number().int().positive(),
      evidenceCount: z.number().int().nonnegative(),
    })
    .nullable()
    .optional(),
  status: z.enum(['pending', 'accepted', 'rejected']),
  reviewedStatement: z.string().nullable(),
  reviewedAtUtc: isoDateTimeSchema.nullable(),
  createdAtUtc: isoDateTimeSchema,
});

export const conversationLearningEnvelopeSchema = z.object({
  data: z.object({
    proposals: z.array(conversationLearningProposalSchema),
    createdCount: z.number().int().nonnegative().default(0),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const conversationLearningReviewInputSchema = z
  .object({
    decision: z.enum(['accept', 'reject']),
  })
  .strict();

export const knowledgeBaseUpdateInputSchema = z.object({
  source: z.string().min(1).nullable().optional(),
  content: jsonObjectSchema,
});

export const plannedWorkoutOverrideInputSchema = z.object({
  planBlockId: z.guid().nullable().optional(),
  title: z.string().min(1),
  workoutType: z.string().min(1),
  status: plannedWorkoutStatusSchema.default('planned'),
  plannedDurationMin: z.number().int().positive().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  structuredWorkout: jsonObjectSchema,
  source: z.string().min(1).nullable().optional(),
});

// Today-card actions (Batch 29). Edit reuses the same duration/intensity dials as
// the same-day override; Swap day takes the target calendar date.
export const todayCardEditInputSchema = z.object({
  durationScalePct: z.number().int().min(50).max(125).nullable().optional(),
  intensityScalePct: z.number().int().min(50).max(120).nullable().optional(),
});

// Batch 147: additive structured-workout source block + the Today-card editor
// contract. Seconds preserve sub-minute reps; power is absolute %FTP.
export const intervalWorkoutLegSchema = z.object({
  durationSec: z.number().int().min(0).max(7200),
  powerPct: z.number().int().min(40).max(200),
  cadenceRpm: z.number().int().min(40).max(130).nullable().optional(),
});

export const intervalWorkoutBlockSchema = z.object({
  repeat: z.number().int().min(1).max(20),
  work: intervalWorkoutLegSchema.extend({ durationSec: z.number().int().min(10).max(7200) }),
  rest: intervalWorkoutLegSchema.extend({ durationSec: z.number().int().min(0).max(3600) }),
});

export const structuredIntervalBlockStepSchema = z.object({
  label: z.string().min(1),
  block: intervalWorkoutBlockSchema,
});

export const intervalEditorEnvelopeSchema = z.object({
  data: z.object({
    plannedWorkoutId: z.guid(),
    current: intervalWorkoutBlockSchema,
    changeTo: intervalWorkoutBlockSchema,
    presets: z.object({
      keep: intervalWorkoutBlockSchema,
      scale: intervalWorkoutBlockSchema,
      sweetSpot: intervalWorkoutBlockSchema,
      zoneTwo: intervalWorkoutBlockSchema,
      // Batch 215: today's Amber/Red adjustment, absent on a Green morning. Must be
      // declared or zod strips it before the editor ever sees it (Batch 214).
      todaysAdjustment: intervalWorkoutBlockSchema.optional(),
    }),
    fixedSteps: z.array(
      z.object({
        index: z.number().int().nonnegative(),
        label: z.string().min(1),
        role: z.string().min(1),
      }),
    ),
    adjustmentVerdict: z.string().nullable().optional(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const intervalEditApproveInputSchema = z.object({
  block: intervalWorkoutBlockSchema,
});

export const intervalEditPreviewEnvelopeSchema = z.object({
  data: z.object({ wholeSessionVo2Minutes: z.number().nonnegative() }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export type IntervalWorkoutBlock = z.infer<typeof intervalWorkoutBlockSchema>;
export type IntervalEditorEnvelope = z.infer<typeof intervalEditorEnvelopeSchema>;

export const todayCardSwapInputSchema = z.object({
  targetDate: isoDateSchema,
});

export const dayCategorySchema = z.enum(['cycle', 'weights', 'flexibility', 'rest']);

// Batch 78: an outdoor ride's Garmin Connect delivery state, so a failed upload is
// visible on the workout rather than silently dropped (#97). Absent for indoor/non-bike.
export const outdoorDeliverySchema = z.object({
  status: z.string().min(1),
  lastError: z.string().nullable().optional(),
});

// Batch 335: the ride on Zwift for an indoor session, and how it stands against its day:
// the plan row's own, a change made for this day, or neither (another day's ride).
export const liveRideSchema = z.object({
  state: z.string().min(1),
  title: z.string(),
  durationMin: z.number().int().nullable().optional(),
  topPowerPct: z.number().int().nullable().optional(),
});

export const planActionWorkoutSchema = z.object({
  id: z.guid(),
  workoutDate: isoDateSchema,
  version: z.number().int(),
  title: z.string().min(1),
  workoutType: z.string().min(1),
  status: z.string().min(1),
  plannedDurationMin: z.number().int().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  source: z.string().nullable().optional(),
  structuredWorkout: jsonObjectSchema.default({}),
  outdoorDelivery: outdoorDeliverySchema.nullable().optional(),
  zwiftRide: liveRideSchema.nullable().optional(),
});

// Batch 88: a non-blocking advisory returned on a *successful* save (the analog of
// apiError). Structured so the copy stays swappable — the UI renders detail inline.
export const apiWarningSchema = z.object({
  code: z.string().min(1),
  detail: z.string().min(1),
});

export const workoutActionResponseSchema = z.object({
  data: z.object({ workout: planActionWorkoutSchema }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
  warnings: z.array(apiWarningSchema).default([]),
});

export const planDayStateSchema = z.object({
  categories: z.array(dayCategorySchema),
  label: z.string().min(1),
  isRest: z.boolean(),
});

export const weekCharacterSchema = z.object({
  label: z.string().min(1),
  sequenceIndex: z.number().int().nullable(),
  blockType: z.string().nullable(),
  isHoliday: z.boolean(),
  isReset: z.boolean().default(false),
});

export const planActivitySchema = z.object({
  activityKind: z.enum(['ride', 'strength', 'flexibility', 'walk']),
  name: z.string().min(1),
  durationMin: z.number().int().nullable(),
  startUtc: isoDateTimeSchema,
});

export const planScheduleDaySchema = z.object({
  date: isoDateSchema,
  dayState: planDayStateSchema,
  workouts: z.array(planActionWorkoutSchema),
  activities: z.array(planActivitySchema).default([]),
  weekCharacter: weekCharacterSchema.nullable().optional(),
  // Batch 343: a plan block covers the day. Absent from an older server.
  inPlan: z.boolean().optional(),
});

export const planScheduleEnvelopeSchema = z.object({
  data: z.object({
    startDate: isoDateSchema,
    days: z.number().int(),
    schedule: z.array(planScheduleDaySchema),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const restructureSignalSchema = z.object({
  fatigued: z.boolean(),
  readinessScore: z.number().int().nullable().optional(),
  hrvStatus: z.string().nullable().optional(),
  recentVerdicts: z.array(z.string()),
  reasons: z.array(z.string()),
});

export const restructureChangeSchema = z.object({
  workoutDate: isoDateSchema,
  fromWorkoutId: z.guid(),
  toWorkoutId: z.guid(),
  reason: z.string().min(1),
});

export const restructureDataSchema = z.object({
  weekStart: isoDateSchema,
  fatigued: z.boolean(),
  changed: z.boolean(),
  signal: restructureSignalSchema,
  changes: z.array(restructureChangeSchema),
  conflictsBefore: z.array(z.tuple([isoDateSchema, isoDateSchema])),
  conflictsAfter: z.array(z.tuple([isoDateSchema, isoDateSchema])),
  notes: z.array(z.string()),
  proposalsCreated: z.number().int(),
});

export const restructureEnvelopeSchema = z.object({
  data: restructureDataSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// Free-form workout editor (Batch 88): an ordered list of segments Mark can build
// in any count/order. Bounds are the *absolute* deliverable floor (power 1-300% FTP,
// positive durations up to the total cap) — the coaching 45-150% band is enforced as
// a non-blocking warning server-side, not here, so an aggressive value still submits.
const FREEFORM_POWER_PCT = z.number().int().min(1).max(300);
const FREEFORM_DURATION_MIN = z.number().int().min(1).max(480);

export const workoutSegmentInputSchema = z.discriminatedUnion('kind', [
  z.object({
    kind: z.literal('ramp'),
    durationMin: FREEFORM_DURATION_MIN,
    startFtpPct: FREEFORM_POWER_PCT,
    endFtpPct: FREEFORM_POWER_PCT,
  }),
  z.object({
    kind: z.literal('steady'),
    durationMin: FREEFORM_DURATION_MIN,
    ftpPct: FREEFORM_POWER_PCT,
  }),
  z.object({
    kind: z.literal('interval'),
    repeats: z.number().int().min(1).max(50),
    workMin: FREEFORM_DURATION_MIN,
    workFtpPct: FREEFORM_POWER_PCT,
    recoverMin: FREEFORM_DURATION_MIN,
    recoverFtpPct: FREEFORM_POWER_PCT,
  }),
]);

export const freeformBikeWorkoutInputSchema = z.object({
  delivery: z.enum(['indoor', 'outdoor']).default('indoor'),
  segments: z.array(workoutSegmentInputSchema).min(1).max(40),
});

export const planAddWorkoutInputSchema = z.object({
  category: z.enum(['cycle', 'weights', 'flexibility']),
  subtype: z.string().min(1).optional(),
  durationMin: z.number().int().min(1).max(180).optional(),
  customBike: freeformBikeWorkoutInputSchema.optional(),
});

export const quickAddOptionSchema = z.object({
  subtype: z.string().min(1),
  label: z.string().min(1),
  defaultDurationMin: z.number().int(),
  minDurationMin: z.number().int(),
  maxDurationMin: z.number().int(),
});

export const quickAddOptionsEnvelopeSchema = z.object({
  data: z.object({
    category: z.string().min(1),
    options: z.array(quickAddOptionSchema),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const planSwapIntoDateInputSchema = z.object({
  plannedWorkoutId: z.guid(),
});

export const planRecordActualInputSchema = z.object({
  label: z.string().min(1).max(120),
  notes: z.string().nullable().optional(),
});

export const dailyLoopWarningSchema = z.object({
  id: z.string().min(1),
  summary: z.string().min(1),
  reason: z.string().min(1),
  status: z.enum(['info', 'active']),
  detail: z.string().nullable().optional(),
});

export const metricBaselineRowSchema = z.object({
  metricKey: z.string().min(1),
  label: z.string().min(1),
  currentValue: z.number().nullable().optional(),
  baselineMedian: z.number().nullable().optional(),
  baselineMean: z.number().nullable().optional(),
  deltaVsBaseline: z.number().nullable().optional(),
  lowerQuartile: z.number().nullable().optional(),
  upperQuartile: z.number().nullable().optional(),
  sampleCount: z.number().int().optional(),
  excludedSampleCount: z.number().int().optional(),
  reliabilityStartDate: z.string().nullable().optional(),
  basis: z.string().min(1).optional(),
  unavailableReason: z.string().min(1).optional(),
});

export const ageComparisonRowSchema = z.object({
  metricKey: z.string().min(1),
  label: z.string().min(1),
  value: z.number(),
  unit: z.string().default(''),
  ageAverage: z.number().nullable(),
  ageBand: z.string().min(1),
  betterDirection: z.enum(['higher', 'lower']),
  tone: z.enum(['good', 'warn', 'neutral']),
  descriptor: z.string().min(1),
  // Healthy age band for sleep-stage rows (Batch 61); null for average rows.
  // Defaulted so pre-Batch-61 cached payloads still parse.
  bandLow: z.number().nullable().default(null),
  bandHigh: z.number().nullable().default(null),
  // Garmin young-adult target for stage-% rows, surfaced only as a Sleep-page
  // contrast; null for rows where Garmin has no comparable target.
  garminTargetLow: z.number().nullable().default(null),
  garminTargetHigh: z.number().nullable().default(null),
});

export const ageComparisonSchema = z.object({
  age: z.number().int().nullable().optional(),
  ageBand: z.string().nullable().optional(),
  fitnessAge: z.number().int().nullable().optional(),
  fitnessAgeDelta: z.number().int().nullable().optional(),
  fitnessAgeTone: z.enum(['good', 'warn', 'neutral']).nullable().optional(),
  rows: z.array(ageComparisonRowSchema).default([]),
  sleepRows: z.array(ageComparisonRowSchema).default([]),
  // Batch 230: the one denominator every sleepRows percentage shares, in words.
  // Optional — a pre-230 stored analysis has no such field.
  sleepStagePctBasis: z.string().min(1).optional(),
  // Batch 250 (HS240-14): the band's own denominator, stated beside the values it
  // judges. Optional — a stored pre-250 analysis carries neither field.
  sleepBandBasis: z.string().min(1).optional(),
  // Batch 250 (HS240-05): what the REM number being judged actually is. Reaches
  // the model's packet; deliberately not rendered as a standalone claim on screen.
  remMeasurementBasis: z.string().min(1).optional(),
});

export const chronicSuggestionDriverSchema = z.object({
  driver: z.string().min(1),
  label: z.string().min(1),
  coefficient: z.number(),
  sampleCount: z.number().int(),
  summary: z.string().nullable().optional(),
  // Batch 231: a correlation is reported with what it is worth. Optional, so a
  // stored pre-231 analysis still parses.
  //
  // Batch 249 stopped *emitting* `confidence`: a word chosen from the size of
  // |r| cannot say how sure it is, and at the gate's own floor `moderate` meant
  // p = 0.53. It stays in the schema because analyses stored before 249 still
  // carry it and must keep parsing. What replaced it is the calendar-adjusted
  // association, its 95% interval, and the sentence that states both.
  confidence: z.enum(['moderate', 'high']).optional(),
  confounds: z.array(z.string().min(1)).optional(),
  adjustedCoefficient: z.number().nullable().optional(),
  intervalLow: z.number().nullable().optional(),
  intervalHigh: z.number().nullable().optional(),
  evidenceSentence: z.string().nullable().optional(),
});

// Batch 72: a chronic REM miss surfaces a focused slice of a wider rotating
// library, so the item carries how the week's set sits inside the whole set.
export const chronicSuggestionRotationSchema = z.object({
  periodLabel: z.string().min(1),
  shown: z.number().int(),
  total: z.number().int(),
  interventionIds: z.array(z.string().min(1)).default([]),
  // Batch 250 (HS240-10): the library mixed A-grade physiology with invented
  // mechanisms in one voice. Each issued lever now says what its REM claim is
  // worth. Optional, so a stored pre-250 analysis still parses.
  evidenceGrades: z.record(z.string(), z.enum(['A', 'B', 'C', 'D'])).optional(),
});

export const chronicSuggestionItemSchema = z.object({
  id: z.string().min(1),
  metricKey: z.string().min(1),
  label: z.string().min(1),
  title: z.string().min(1),
  summary: z.string().min(1),
  tone: z.enum(['watch', 'protect']),
  priority: z.number().int(),
  evidence: z.array(z.string()).default([]),
  actions: z.array(z.string()).default([]),
  driver: chronicSuggestionDriverSchema.nullable().optional(),
  rotation: chronicSuggestionRotationSchema.nullable().optional(),
});

export const chronicSuggestionsSchema = z.object({
  status: z.enum(['insufficient_history', 'clear', 'active']),
  headline: z.string().min(1),
  summary: z.string().min(1),
  evidenceWindow: z.object({
    startDate: isoDateSchema,
    endDate: isoDateSchema,
    weeks: z.number().int(),
    nightsObserved: z.number().int(),
    nightsRequired: z.number().int(),
  }),
  items: z.array(chronicSuggestionItemSchema).default([]),
});

// Batch 320: one thing for tonight, from the reason this morning was cautious.
export const tonightAdviceSchema = z.object({
  key: z.string(),
  reason: z.string(),
  line: z.string(),
  evidence: z.string(),
});

// Batch 320: last night's advice, and his answer if he has given one.
export const tonightAdviceCheckInSchema = z.object({
  givenOn: isoDateSchema,
  key: z.string(),
  line: z.string(),
  answer: z.enum(['followed', 'not_followed']).nullable().optional(),
});

export const remInterventionCheckInSchema = z.object({
  assignmentId: z.guid(),
  periodLabel: z.string().regex(/^\d{4}-W\d{2}$/),
  windowStart: isoDateSchema,
  windowEnd: isoDateSchema,
  wakeDate: isoDateSchema,
  interventions: z.array(
    z.object({
      id: z.string().min(1),
      action: z.string().min(1),
      status: z.enum(['applied', 'not_applied', 'unknown']),
    }),
  ),
});

// --- Rate & correct any summary (Batch 64, Decision #137) ---
// Two axes, chosen per content type (a suggestion can't be "inaccurate"):
// summaries rate accuracy, suggested edits rate agreement.
export const feedbackKindSchema = z.enum(['summary', 'suggestion']);
export const feedbackSummaryRatingSchema = z.enum(['spot_on', 'a_bit_off', 'way_off']);
export const feedbackSuggestionRatingSchema = z.enum(['agree', 'not_for_me', 'already_doing']);
export const feedbackRatingSchema = z.union([
  feedbackSummaryRatingSchema,
  feedbackSuggestionRatingSchema,
]);

// One-tap "what's off" reasons, scoped by kind (Batch 118). Revealed alongside
// the free-text box on a negative tap — the reason is a faster, more Mark-legible
// signal than typing, and the correction text stays available for anything the
// tags don't capture.
export const feedbackSummaryReasonTagSchema = z.enum([
  'sleep_read',
  'load_read',
  'thermal_read',
  'plan_mismatch',
  'other',
]);
export const feedbackSuggestionReasonTagSchema = z.enum([
  'too_cautious',
  'too_aggressive',
  'bad_timing',
  'not_practical',
  'other',
]);
export const feedbackReasonTagSchema = z.union([
  feedbackSummaryReasonTagSchema,
  feedbackSuggestionReasonTagSchema,
]);

const feedbackRatingMatchesKind = (value: {
  kind: 'summary' | 'suggestion';
  rating: string;
}): boolean => {
  const allowed =
    value.kind === 'summary'
      ? feedbackSummaryRatingSchema.options
      : feedbackSuggestionRatingSchema.options;
  return (allowed as readonly string[]).includes(value.rating);
};

const feedbackReasonTagsMatchKind = (value: {
  kind: 'summary' | 'suggestion';
  reasonTags?: string[];
}): boolean => {
  const allowed =
    value.kind === 'summary'
      ? feedbackSummaryReasonTagSchema.options
      : feedbackSuggestionReasonTagSchema.options;
  return (value.reasonTags ?? []).every((tag) => (allowed as readonly string[]).includes(tag));
};

export const feedbackSchema = z.object({
  id: z.guid(),
  analysisId: z.guid(),
  kind: feedbackKindSchema,
  rating: feedbackRatingSchema,
  correctionText: z.string().nullable().optional(),
  reasonTags: z.array(feedbackReasonTagSchema).default([]),
  createdAtUtc: isoDateTimeSchema,
});

export const feedbackInputSchema = z
  .object({
    kind: feedbackKindSchema,
    rating: feedbackRatingSchema,
    correctionText: z.string().max(2000).nullable().optional(),
    reasonTags: z.array(feedbackReasonTagSchema).optional(),
  })
  .refine(feedbackRatingMatchesKind, {
    error: 'rating is not valid for the given kind',
    path: ['rating'],
  })
  .refine(feedbackReasonTagsMatchKind, {
    error: 'reasonTags contains a tag that is not valid for the given kind',
    path: ['reasonTags'],
  });

// --- The coach conversation (Batch 119, opened up by Batch 179) ---
// One rolling thread. `analysisId` is the read a question was asked from when
// there is one — a context seed, not a fence — and is null for the surfaces
// with no `analyses` row of their own (Sleep, the breathwork/strength/walking
// briefs, or a cold open), which carry `originKind`/`originDate` instead. A
// `proposedPlannedWorkoutId` on an assistant turn is set by a deterministic
// keyword check on Mark's own question (never the model) plus today's real plan
// state — the frontend offers a confirm button that calls the existing
// workout-delivery propose endpoint, not a new one.
export const briefMessageRoleSchema = z.enum(['user', 'assistant']);

export const coachOriginKindSchema = z.enum([
  'general',
  'home',
  'morning_brief',
  'sleep',
  'week',
  'workout',
  'trends',
  'reviews',
  'weekly_review',
  'state_change',
  'environment',
  'breathwork',
  'strength',
  'walking',
  'check_in',
  // Batch 324: the plan builder, where his proposed next plan waits.
  'next_plan',
]);

// Origin kinds the coach itself writes rather than Mark asking from a surface
// (Batch 187's weekly review, Batch 193's state-change turn) — these are the
// ones the launcher's unread dot should light for, widened from a single
// hard-coded kind (Batch 193.4, UX192-04/CR189-01) so the set stays a single
// list backend and frontend both read instead of an inline equality check.
export const PROACTIVE_COACH_ORIGIN_KINDS = [
  'weekly_review',
  'state_change',
] as const satisfies readonly z.infer<typeof coachOriginKindSchema>[];

// Batch 264: the interval change an answer actually carries. Before this, a
// negotiated change existed only in the coach's prose and the affordance under
// it re-proposed the *stored* session, so "I'll get that queued up — 2×10 min
// blocks of 35s/25s" proposed the unchanged 40s/20s ride, twice. The five
// numbers the coach may change are validated server-side against today's live
// plan row before this is written, so `changeTo` is a real block, not a claim.
export const coachIntervalChangeReasonSchema = z.enum([
  'not_editable',
  'malformed',
  'out_of_range',
  'unchanged',
]);

export const coachIntervalChangeSchema = z.discriminatedUnion('status', [
  z.object({
    status: z.literal('proposed'),
    plannedWorkoutId: z.guid(),
    plannedWorkoutVersion: z.number().int().nullable().optional(),
    /** Equal sibling sets move together (Batch 263), so the card says how many. */
    matchingSets: z.number().int().min(1),
    current: intervalWorkoutBlockSchema,
    changeTo: intervalWorkoutBlockSchema,
    currentLabel: z.string().min(1),
    changeToLabel: z.string().min(1),
    heldConstant: z.array(z.string()),
  }),
  // An offer the app could not carry is said so in one line rather than left as
  // a claim with nothing under it — which is the 2026-09-08 failure exactly.
  z.object({
    status: z.literal('unavailable'),
    reason: coachIntervalChangeReasonSchema,
  }),
]);

// Batch 324: the change to his proposed next plan an answer offers, checked server-side
// against the draft as it stood (`plan_conversation.plan_change_offer`), and what became of
// it. `summary` is the change in the signed-off words; `words` is why it was not made.
export const coachPlanChangeSchema = z.discriminatedUnion('status', [
  z
    .object({
      status: z.literal('proposed'),
      change: jsonObjectSchema,
      summary: z.string().min(1),
      planName: z.string().nullable().optional(),
      generatedAtUtc: z.string().nullable().optional(),
      revision: z.number().int().nonnegative(),
    })
    .loose(),
  z
    .object({
      status: z.literal('applied'),
      summary: z.string().min(1),
      appliedAtUtc: z.string().min(1),
      appliedRevision: z.number().int().nonnegative(),
    })
    .loose(),
  z
    .object({
      status: z.literal('stale'),
      words: z.string().min(1),
    })
    .loose(),
  z.object({
    status: z.literal('unavailable'),
    reason: z.string().min(1),
    words: z.string().min(1),
  }),
]);

export const briefMessageSchema = z.object({
  id: z.guid(),
  analysisId: z.guid().nullable(),
  originKind: z.string().nullable().optional(),
  originDate: isoDateSchema.nullable().optional(),
  role: briefMessageRoleSchema,
  content: z.string().min(1),
  proposedPlannedWorkoutId: z.guid().nullable().optional(),
  proposedIntervalChange: coachIntervalChangeSchema.nullable().optional(),
  proposedPlanChange: coachPlanChangeSchema.nullable().optional(),
  createdAtUtc: isoDateTimeSchema,
});

export const appliedPlanChangeEnvelopeSchema = z.object({
  data: briefMessageSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});


export const briefMessageInputSchema = z.object({
  question: z.string().min(1).max(1000),
});

export const coachMessageInputSchema = z.object({
  question: z.string().min(1).max(1000),
  analysisId: z.guid().optional(),
  originKind: coachOriginKindSchema.optional(),
  originDate: isoDateSchema.optional(),
});

export const briefMessageTurnSchema = z.object({
  userMessage: briefMessageSchema,
  assistantMessage: briefMessageSchema,
});

// --- Batch 152: a completed workout's persisted post-workout read ---
// The Week detail sheet fetches this lazily when a completed workout is tapped,
// so Mark can look back at how he actually performed (not just the plan). It is
// the stored `analyses` row for that planned workout — retrieved, never
// regenerated — carrying the `analysisId` the FeedbackControl and follow-up chat
// are keyed to. `read` is null when the session is completed but no read exists
// yet (still generating, or generation failed). `verdict` is the post-session
// recovery status string, not the morning Green/Amber/Red. Batch 159 adds an
// explicit activity-scoped generation state so a missing read is no longer
// overloaded to mean absent, in flight, or failed.
export const workoutReadSchema = z.object({
  analysisId: z.guid(),
  analysisType: z.string().min(1),
  verdict: z.string().nullable().optional(),
  generatedAtUtc: isoDateTimeSchema,
  outputMarkdown: z.string(),
  feedback: feedbackSchema.nullable().optional(),
});
export type WorkoutRead = z.infer<typeof workoutReadSchema>;

export const workoutReadEnvelopeSchema = z.object({
  data: z.object({
    state: z.enum(['absent', 'generating', 'failed', 'ready']),
    reason: z.string().nullable().optional(),
    read: workoutReadSchema.nullable(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});
export type WorkoutReadEnvelope = z.infer<typeof workoutReadEnvelopeSchema>;

// Batch 66 (#139): on an Amber/Red morning with a hard session scheduled, the
// verdict carries a concrete week-swap the app can apply in one tap (move the
// hard session to `moveToDate`, pull the easier `bringForwardTitle` forward).
export const swapSuggestionSchema = z.object({
  hardWorkoutId: z.guid(),
  hardTitle: z.string(),
  hardCategory: z.string(),
  hardDate: z.string().optional(),
  hardWeekday: z.string().optional(),
  moveToDate: z.string(),
  moveToWeekday: z.string(),
  bringForwardWorkoutId: z.guid().optional(),
  bringForwardTitle: z.string(),
});
export type SwapSuggestion = z.infer<typeof swapSuggestionSchema>;

// Batch 70 (#143): the week's protected quality mix (VO2×1 / Sweet-Spot×1 /
// Zone-2×3, derived from the plan) reported as done/due/at-risk, plus — when a
// cautious morning eases today's hard session — whether it is re-patched to a
// later day this week or explicitly not made up.
// Batch 217: `basis` is one readable sentence saying how `target` and `done`
// were reached. Optional because a stored pre-217 read carries none, and an old
// brief must keep rendering rather than failing to parse.
export const weeklyMixBucketSchema = z.object({
  bucket: z.string(),
  label: z.string(),
  target: z.number(),
  done: z.number(),
  due: z.number(),
  remainingPlanned: z.number().optional(),
  atRisk: z.boolean(),
  basis: z.string().optional(),
});
export type WeeklyMixBucket = z.infer<typeof weeklyMixBucketSchema>;

export const weeklyMixShortfallSchema = z.object({
  bucket: z.string(),
  label: z.string(),
  repatched: z.boolean(),
  moveToWeekday: z.string().nullable().optional(),
  moveToDate: z.string().nullable().optional(),
  message: z.string(),
});
export type WeeklyMixShortfall = z.infer<typeof weeklyMixShortfallSchema>;

// Batch 299: under the graded verdict an Amber eases today's hard intervals a zone at
// full length, so the session is still in the week: "eased, not lost". Absent on a
// ladder read and on any read stored before it.
export const weeklyMixEasedSchema = z.object({
  bucket: z.string(),
  label: z.string(),
  message: z.string(),
});
export type WeeklyMixEased = z.infer<typeof weeklyMixEasedSchema>;

// Batch 415: a move he can still take for one of this week's hard sessions, with what its
// button needs. Sent only while the move is on offer, so once it is taken, or the easier
// ride is, the box stops suggesting it.
export const weeklyMixMoveSchema = z.object({
  bucket: z.string(),
  label: z.string(),
  workoutId: z.guid(),
  moveToDate: z.string(),
  moveToWeekday: z.string(),
  message: z.string(),
});
export type WeeklyMixMove = z.infer<typeof weeklyMixMoveSchema>;

export const weeklyMixSchema = z.object({
  weekStart: z.string(),
  subjectDate: z.string().optional(),
  buckets: z.array(weeklyMixBucketSchema).default([]),
  shortfall: weeklyMixShortfallSchema.nullable().optional(),
  eased: weeklyMixEasedSchema.nullable().optional(),
  move: weeklyMixMoveSchema.nullable().optional(),
});
export type WeeklyMix = z.infer<typeof weeklyMixSchema>;

// Batch 86 (#159): the deterministic "Today" action block rendered above the brief
// prose. Each entry is scannable on its own; where it references a workout it is
// tappable through the rail Home already uses (approve_ride -> approve-adjustment,
// apply_swap -> swap). The structured data is durable; the visual layout is
// deliberately swappable so the format can be tuned after Mark reacts.
// Batch 306: on a tired morning Mark picks how to ride the hard session
// (pick_ride -> approve-adjustment?variant=...). Until he picks, the planned
// session stays on Zwift.
export const todayActionChoiceSchema = z.object({
  variant: z.enum(['zone2', 'tempo']),
  label: z.string(),
});
export type TodayActionChoice = z.infer<typeof todayActionChoiceSchema>;

export const todayActionSchema = z.object({
  kind: z.enum(['approve_ride', 'pick_ride', 'apply_swap', 'sleep', 'thermal']),
  title: z.string(),
  detail: z.string().nullable().optional(),
  plannedWorkoutId: z.guid().nullable().optional(),
  targetDate: z.string().nullable().optional(),
  href: z.string().nullable().optional(),
  choices: z.array(todayActionChoiceSchema).optional(),
});
export type TodayAction = z.infer<typeof todayActionSchema>;

// Batch 273: the working behind one derived figure (`services/provenance.py`),
// rendered by the "How these numbers were worked out" panel (273.2). Envelopes
// carry provenance as `unknown[]` and the panel parses each entry on its own, so
// one malformed entry drops a row rather than breaking the page.
export const provenanceEntrySchema = z.object({
  figure: z.string().min(1),
  label: z.string(),
  value: z.number().nullable(),
  units: z.string().nullable().optional(),
  rule: z.string(),
  window: z
    .object({
      kind: z.string(),
      startUtc: z.string().nullable().optional(),
      endUtc: z.string().nullable().optional(),
      label: z.string().nullable().optional(),
    })
    .nullable()
    .optional(),
  sources: z.record(z.string(), z.unknown()).default({}),
  threshold: z
    .object({
      name: z.string(),
      comparedAgainst: z.number().nullable(),
      units: z.string().nullable().optional(),
      source: z.string().nullable().optional(),
    })
    .nullable()
    .optional(),
});
export type ProvenanceEntry = z.infer<typeof provenanceEntrySchema>;

export const acutePhysiologySchema = z.object({
  status: z.enum(['clear', 'triggered', 'insufficient_data']).optional(),
  standingLine: z.string().min(1).optional(),
  requiresBikeRest: z.boolean().optional(),
  // Batch 294: a reported symptom rules out training of any kind, not only the bike.
  requiresTrainingRest: z.boolean().optional(),
  triggeredSignals: z.array(z.string()).default([]),
  dataSufficiency: z
    .object({
      status: z.enum(['sufficient', 'insufficient_data']),
      message: z.string().nullable().optional(),
      missingRows: z.array(z.string()).default([]),
    })
    .optional(),
  escalations: z
    .array(
      z.object({
        // Batch 294 added 'symptoms'. Any string parses, so a signal added on the server
        // first never breaks the page that reads it.
        kind: z.string().min(1),
        // Batch 293: rest takes Mark off the bike, watch is surveillance, ease explains
        // an Amber cap. Absent on packets stored before it.
        level: z.enum(['rest', 'watch', 'ease']).optional(),
        message: z.string().min(1),
      }),
    )
    .default([]),
  // Batch 273.2: only the working is read here; the rest of the rail stays server-side.
  overnightHrv: z.object({ provenance: z.array(z.unknown()).default([]) }).optional(),
  // Batch 298: the notices carry the graded verdict's words, so a single mild sign is
  // headed "Counted in today's call" rather than "Why today is capped".
  gradedWording: z.boolean().optional(),
});
export type AcutePhysiology = z.infer<typeof acutePhysiologySchema>;

// Batch 313: today's call — what to do today in a coach's words, and how recovered he
// is. The server picks it from the stored morning by one rule (`services/todays_call`),
// so Home, the brief page, the written brief and the coach chat read one copy. Any
// string parses for `reading` and `look`, so a value added on the server first never
// breaks the page that reads it.
export const todaysCallSchema = z.object({
  state: z.number().int(),
  key: z.string(),
  headline: z.string().min(1),
  line: z.string(),
  reading: z.string(),
  readingWords: z.string().min(1),
  look: z.string(),
  // Batch 415: one more sentence, only while a later day's session has a move on offer.
  weekMove: z.string().optional(),
});
export type TodaysCall = z.infer<typeof todaysCallSchema>;

export const dailyLoopAnalysisSchema = z.object({
  id: z.guid(),
  generatedAtUtc: isoDateTimeSchema,
  verdict: verdictSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  outputMarkdown: z.string(),
  planAdjustments: z.array(z.string()).default([]),
  reasons: z.array(z.string()).default([]),
  readinessInterpretation: z.string().nullable().optional(),
  thermalReview: jsonObjectSchema.default({}),
  metricsVsBaselines: z.array(metricBaselineRowSchema).default([]),
  // A prefault is parsed, so a read with no comparison still gets `sleepRows: []`; Zod 4's
  // `.default()` hands its value back unparsed, where Zod 3's parsed it.
  ageComparison: ageComparisonSchema.prefault({ rows: [] }),
  swapSuggestion: swapSuggestionSchema.nullable().optional(),
  weeklyMix: weeklyMixSchema.nullable().optional(),
  todayActions: z.array(todayActionSchema).default([]),
  acutePhysiology: acutePhysiologySchema.optional(),
  feedback: feedbackSchema.nullable().optional(),
  // Batch 296: which engine set the colour, and Green with the targets held. Absent on
  // a read stored before the switch, which reads as the ladder and not held.
  verdictEngine: z.string().nullable().optional(),
  verdictHeld: z.boolean().optional(),
  // Batch 298: the light week ("consolidation", "taper", …) the graded verdict held
  // today's session in, so the headline says the session stands.
  verdictLightWeekHold: z.string().nullable().optional(),
  // Batch 317: why today is this call, in one line with his numbers (the graded verdict's
  // stored summary), shown under the hero. Absent on a morning the ladder graded.
  verdictSummary: z.string().nullable().optional(),
  // Batch 404: the app's line naming a holiday or trip as the likely cause.
  verdictCause: z.string().nullable().optional(),
  // Batch 406: the app's line on his first mornings home after a holiday.
  verdictReturn: z.string().nullable().optional(),
  // Batch 408: the app's line for each of today's hard sessions that repeats his last one.
  verdictRepeats: z.array(z.string()).optional(),
  // Batch 297: his check-in note may name a symptom, so Home asks the symptom question.
  // Absent on a read stored before the notes reader.
  notesAsk: z.boolean().optional(),
  notesAskWords: z.string().nullable().optional(),
  // Batch 303: the question is about a possible chest or heart symptom and today's hard
  // session is an easy ride until he answers, so the card says so. Absent before it.
  notesAskEases: z.boolean().optional(),
  // Batch 339: "note" (his check-in's or a session's) or "coach" (he told the coach).
  notesAskSource: z.string().nullable().optional(),
  notesReadingStatus: z.string().nullable().optional(),
  // Batch 302: when the brief itself was written. `generatedAtUtc` is when the morning
  // was graded and first shown, which after an outage can be hours earlier. Absent on a
  // brief stored before the batch, and on a morning with no brief.
  briefWrittenAtUtc: isoDateTimeSchema.nullable().optional(),
  // Batch 313: the call, stored with the morning (or read with the same rule from a
  // morning stored before it). Absent only from a server older than the batch.
  todaysCall: todaysCallSchema.nullable().optional(),
  // Batch 315: the chest or heart follow-up, while it is open. Absent on a morning
  // stored before it, and from an older server.
  chestFollowUp: chestFollowUpSchema.nullable().optional(),
  feverFollowUp: feverFollowUpSchema.nullable().optional(),
});

export const rideIntervalSchema = z.object({
  index: z.number(),
  label: z.string(),
  role: z.string(),
  durationSec: z.number(),
  avgPowerWatts: z.number().nullable().optional(),
  maxPowerWatts: z.number().nullable().optional(),
  normalizedPowerWatts: z.number().nullable().optional(),
  pctFtp: z.number().nullable().optional(),
  peakPctFtp: z.number().nullable().optional(),
  powerZone: z.string().nullable().optional(),
  avgHeartRateBpm: z.number().nullable().optional(),
  maxHeartRateBpm: z.number().nullable().optional(),
  avgCadenceRpm: z.number().nullable().optional(),
  targetPctFtpLow: z.number().nullable().optional(),
  targetPctFtpHigh: z.number().nullable().optional(),
  cadenceTargetRpm: z.number().nullable().optional(),
  adherence: z.enum(['on', 'over', 'under']).nullable().optional(),
  // Batch 214: a short effort is graded on its peak, not its window mean, and a grade
  // is withheld outright when the window provably did not sit on the effort. Both
  // must reach the screen or the table shows a sprint "on target" beside a mean that
  // looks like a miss, or shows nothing at all where it should say it could not tell.
  gradedPctFtp: z.number().nullable().optional(),
  gradeBasis: z.string().nullable().optional(),
  gradeWithheldReason: z.string().nullable().optional(),
  fade: z.boolean().nullable().optional(),
  hrDriftPct: z.number().nullable().optional(),
});

export const dailyLoopPostWorkoutAnalysisSchema = z.object({
  id: z.guid(),
  activityId: z.guid().nullable().optional(),
  plannedWorkoutId: z.guid().nullable().optional(),
  activityName: z.string().nullable().optional(),
  activityType: z.string().nullable().optional(),
  generatedAtUtc: isoDateTimeSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  outputMarkdown: z.string(),
  recoveryDecision: jsonObjectSchema.default({}),
  timeSeriesSummary: jsonObjectSchema.default({}),
  intervals: z.array(rideIntervalSchema).default([]),
  execution: jsonObjectSchema.default({}),
  tomorrowImpact: z.string().nullable().optional(),
  postRideCheckIn: manualEntrySchema.nullable().optional(),
  feedback: feedbackSchema.nullable().optional(),
});

export const dailyLoopPostFlexibilityAnalysisSchema = z.object({
  id: z.guid(),
  activityId: z.guid().nullable().optional(),
  activityName: z.string().nullable().optional(),
  activityType: z.string().nullable().optional(),
  generatedAtUtc: isoDateTimeSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  outputMarkdown: z.string(),
  heartRateReview: jsonObjectSchema.default({}),
  consistency: jsonObjectSchema.default({}),
  activityCheckIn: manualEntrySchema.nullable().optional(),
  feedback: feedbackSchema.nullable().optional(),
});

export const dailyLoopPostStrengthAnalysisSchema = z.object({
  id: z.guid(),
  activityId: z.guid().nullable().optional(),
  activityName: z.string().nullable().optional(),
  activityType: z.string().nullable().optional(),
  generatedAtUtc: isoDateTimeSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  outputMarkdown: z.string(),
  heartRateReview: jsonObjectSchema.default({}),
  consistency: jsonObjectSchema.default({}),
  activityCheckIn: manualEntrySchema.nullable().optional(),
  feedback: feedbackSchema.nullable().optional(),
});

export const dailyLoopPostWalkAnalysisSchema = z.object({
  id: z.guid(),
  activityId: z.guid().nullable().optional(),
  activityName: z.string().nullable().optional(),
  activityType: z.string().nullable().optional(),
  generatedAtUtc: isoDateTimeSchema,
  promptVersion: z.string().min(1),
  modelName: z.string().nullable().optional(),
  outputMarkdown: z.string(),
  heartRateReview: jsonObjectSchema.default({}),
  paceReview: jsonObjectSchema.default({}),
  activeRecoveryContext: jsonObjectSchema.default({}),
  activityCheckIn: manualEntrySchema.nullable().optional(),
  feedback: feedbackSchema.nullable().optional(),
});

export const pendingPostWorkoutActivitySchema = z.object({
  activityId: z.guid(),
  activityName: z.string().min(1),
  activityType: z.string().min(1),
  activityKind: z.enum(['ride', 'strength', 'flexibility', 'walk']),
  plannedWorkoutId: z.guid().nullable().optional(),
  startUtc: isoDateTimeSchema,
  durationMin: z.number().int().nullable().optional(),
  checkIn: manualEntrySchema.nullable().optional(),
});

export const dailyLoopDeliverySchema = z.object({
  // The live Zwift event for the slot (push-on-plan-set delivers the baseline).
  liveStatus: z.string().nullable(),
  intervalsEventId: z.string().nullable(),
  // True when an un-acted coach adjustment is waiting → the card's "changes" state.
  changed: z.boolean(),
  adjustment: jsonObjectSchema.nullable(),
  liveRide: liveRideSchema.nullable().optional(),
});

export const dailyLoopPlannedWorkoutSchema = plannedWorkoutSchema.extend({
  adherence: manualEntrySchema.nullable().optional(),
  delivery: dailyLoopDeliverySchema.nullable().optional(),
});

export const dailyLoopFanSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  model: z.string().nullable().optional(),
  autoEnabled: z.boolean(),
  autoTarget: z.boolean(),
  // 'manual' (auto off) | 'control' | 'winddown' | 'idle' (overnight phases).
  mode: z.string().min(1),
  // The autopilot's intended on/off; null when unknown (manual, or no fresh temp).
  isOn: z.boolean().nullable(),
  speed: z.number().int().nullable(),
  oscillating: z.boolean().nullable().optional(),
  presetMode: z.string().nullable().optional(),
  respondingToC: z.number().nullable(),
  nextOnLocalTime: z.string().nullable().optional(),
});

export const dailyLoopThermalStateSchema = z.object({
  latestTemperatureC: z.number().nullable().optional(),
  targetTemperatureC: z.number().nullable().optional(),
  capturedAtUtc: isoDateTimeSchema.nullable().optional(),
  overnightLowC: z.number().nullable().optional(),
  overnightWindMaxMph: z.number().nullable().optional(),
  overnightWindGustMph: z.number().nullable().optional(),
  overnightWindDirectionDeg: z.number().min(0).max(360).nullable().optional(),
  overnightRelativeHumidityMeanPct: z.number().min(0).max(100).nullable().optional(),
  thermalReview: jsonObjectSchema.default({}),
  fans: z.array(dailyLoopFanSchema).default([]),
});

export const sleepProjectionSchema = z.object({
  status: z.enum(['personalized', 'fallback']),
  tone: z.enum(['routine', 'protect', 'watch']),
  headline: z.string().min(1),
  summary: z.string().min(1),
  evidence: z.array(z.string()).default([]),
  prepActions: z.array(z.string()).default([]),
  protocol: jsonObjectSchema.default({}),
});

export const fanAutoInputSchema = z.object({
  enabled: z.boolean(),
});

export const fanCommandInputSchema = z.object({
  power: z.boolean().nullable().optional(),
  speed: z.number().int().min(1).max(9).nullable().optional(),
});

export const fanEnvelopeSchema = z.object({
  data: z.object({
    autoEnabled: z.boolean(),
    isOn: z.boolean().nullable().optional(),
    speed: z.number().int().nullable().optional(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// Overnight bedroom chart (Batch 31) — GET /api/v1/bedroom/overnight.
export const bedroomTemperaturePointSchema = z.object({
  t: isoDateTimeSchema,
  c: z.number(),
});

export const bedroomFanPointSchema = z.object({
  t: isoDateTimeSchema,
  on: z.boolean().nullable(),
  speed: z.number().int().nullable(),
  // apply | hold | no_data | auto_off | unreachable | winddown
  action: z.string().min(1),
  reason: z.string().nullable(),
  observedTempC: z.number().nullable(),
  autoEnabled: z.boolean(),
});

export const bedroomSleepStageSpanSchema = z.object({
  start: isoDateTimeSchema,
  end: isoDateTimeSchema,
  // deep | light | rem | awake | unknown
  stage: z.string().min(1),
});

export const bedroomOvernightSleepSchema = z.object({
  start: isoDateTimeSchema.nullable(),
  end: isoDateTimeSchema.nullable(),
  score: z.number().int().nullable(),
  ageAdjustedScore: z.number().int().nullable(),
  durationSec: z.number().int().nullable(),
  awakeSec: z.number().int().nullable(),
  restlessMoments: z.number().int().nullable(),
  stages: z.array(bedroomSleepStageSpanSchema).default([]),
});

export const bedroomOvernightThresholdsSchema = z.object({
  onC: z.number(),
  criticalC: z.number(),
  // Batch 376: the lines the chart draws (Batch 366's): cold below, warm from.
  coldC: z.number().default(18),
  warmC: z.number().default(24),
});

export const bedroomOvernightSummarySchema = z.object({
  minTempC: z.number().nullable(),
  maxTempC: z.number().nullable(),
  fanRanMinutes: z.number().int(),
  peakSpeed: z.number().int().nullable(),
  warningMinutes: z.number().int(),
  criticalMinutes: z.number().int(),
  roomVerdict: z.enum(['green', 'amber', 'red']),
  // Batch 376: what the badge shows; absent from an older API, which shows no badge.
  warmMinutes: z.number().int().default(0),
  coldMinutes: z.number().int().default(0),
  roomFeel: z.enum(['comfortable', 'warm', 'cold']).optional(),
});

export const bedroomOvernightSchema = z.object({
  night: isoDateSchema,
  timezone: z.string().min(1),
  windowStartUtc: isoDateTimeSchema,
  windowEndUtc: isoDateTimeSchema,
  thresholds: bedroomOvernightThresholdsSchema,
  temperature: z.array(bedroomTemperaturePointSchema),
  fan: z.array(bedroomFanPointSchema),
  sleep: bedroomOvernightSleepSchema.nullable(),
  summary: bedroomOvernightSummarySchema.nullable(),
  nights: z.array(isoDateSchema),
});

export const bedroomOvernightEnvelopeSchema = z.object({
  data: bedroomOvernightSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// Sleep calendar verdict history (Batch 120) — GET /api/v1/sleep/verdicts.
export const sleepCalendarVerdictMapSchema = z.record(isoDateSchema, verdictSchema);

// Batch 313: each day's reading (Recovered, Some fatigue, Still recovering) and whether
// it was a rest day, as today's call reads them. `verdicts` stays for a client cached
// from before it.
export const sleepCalendarDaySchema = z.object({
  reading: z.string().nullable(),
  restDay: z.boolean(),
});
export type SleepCalendarDay = z.infer<typeof sleepCalendarDaySchema>;

export const sleepCalendarVerdictsSchema = z.object({
  from: isoDateSchema,
  to: isoDateSchema,
  verdicts: sleepCalendarVerdictMapSchema,
  days: z.record(isoDateSchema, sleepCalendarDaySchema).optional(),
});

export const sleepCalendarVerdictsEnvelopeSchema = z.object({
  data: sleepCalendarVerdictsSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const loopStateSchema = z.object({
  dayPhase: z.enum(['rest_day', 'pre_training', 'post_training', 'wind_down']),
  blockPhase: z
    .enum(['build', 'recovery', 'taper', 'consolidation', 'transition'])
    .nullable(),
  nextAction: z.enum(['await_training', 'review_session', 'wind_down', 'rest']),
  atBlockBoundary: z.boolean(),
});

export const dailyLoopHolidayStateSchema = z.object({
  isActive: z.boolean(),
  awayTonight: z.boolean().optional(),
  activeWindow: z
    .object({
      startDate: isoDateSchema,
      endDate: isoDateSchema,
    })
    .nullable(),
});

// Batch 326: whether rides reach Zwift, from the newest reading of the intervals.icu
// account. `state` is a plain string (ok, login_due, paused, unlinked, unknown) so a
// state a newer server adds can never fail the whole day's parse; the app treats any
// state it does not know as "can't check".
export const dailyLoopZwiftRailSchema = z.object({
  state: z.string(),
  pauseDate: isoDateSchema.nullable(),
  showLoginReminder: z.boolean(),
  checkedAtUtc: z.string().nullable(),
});

// Batch 336.1: a ramp test's result while it waits for his decision (7 days). ftpWatts is
// three-quarters of the best minute; he may set Zwift's own number within the range.
export const dailyLoopFtpTestSchema = z.object({
  plannedWorkoutId: z.string(),
  testDate: isoDateSchema,
  bestMinuteWatts: z.number().int(),
  ftpWatts: z.number().int(),
  currentFtpWatts: z.number().int().nullable(),
  ownNumberMin: z.number().int(),
  ownNumberMax: z.number().int(),
});
export type DailyLoopFtpTest = z.infer<typeof dailyLoopFtpTestSchema>;

export const dailyLoopSchema = z.object({
  subjectDate: isoDateSchema,
  timezone: z.string().min(1),
  // Batch 48 explicit loop-state model. Optional so a stale cached payload
  // (pre-48) still parses; the frontend falls back to local derivation.
  loopState: loopStateSchema.optional(),
  holiday: dailyLoopHolidayStateSchema,
  // Batch 116 — explicit opt-in for the hosted/neural read-aloud voice; false
  // (the default) means the brief only ever reads aloud on-device (#179/#184).
  hostedTtsConsent: z.boolean(),
  morningAnalysis: dailyLoopAnalysisSchema.nullable(),
  // Batch 302: today's morning as graded, while its brief is being written or after it
  // failed: the colour, the notices, the plan lines and Today's actions, with
  // `outputMarkdown` empty. `morningAnalysis` stays "a written brief", so a payload
  // from before the batch, and a client from before it, both read as they always did.
  gradedMorning: dailyLoopAnalysisSchema.nullable().optional(),
  // Batch 141: the state of today's brief generation, so the app can show an
  // honest, retryable error instead of an endless "Writing your brief" when a
  // generation fails (e.g. the 2026-07-21 Anthropic credit outage). Optional +
  // nullable so a pre-141 cached payload still parses; absent/null = no signal.
  briefGeneration: z
    .object({
      status: z.enum(['generating', 'ready', 'failed']),
      reason: z.string().nullable(),
    })
    .nullable()
    .optional(),
  dailyMetrics: dailyMetricSchema.nullable(),
  sleep: sleepSchema.nullable(),
  manualEntry: manualEntrySchema.nullable(),
  postWorkoutAnalyses: z.array(dailyLoopPostWorkoutAnalysisSchema).default([]),
  postFlexibilityAnalyses: z.array(dailyLoopPostFlexibilityAnalysisSchema).default([]),
  postStrengthAnalyses: z.array(dailyLoopPostStrengthAnalysisSchema).default([]),
  postWalkAnalyses: z.array(dailyLoopPostWalkAnalysisSchema).default([]),
  pendingPostWorkoutActivities: z.array(pendingPostWorkoutActivitySchema).optional(),
  plannedWorkouts: z.array(dailyLoopPlannedWorkoutSchema),
  thermalState: dailyLoopThermalStateSchema,
  sleepProjection: sleepProjectionSchema.optional(),
  chronicSuggestions: chronicSuggestionsSchema.optional(),
  remInterventionCheckIn: remInterventionCheckInSchema.nullable().optional(),
  // Batch 320: absent from an older server.
  tonightAdvice: tonightAdviceSchema.nullable().optional(),
  tonightAdviceCheckIn: tonightAdviceCheckInSchema.nullable().optional(),
  dataQualityWarnings: z.array(dailyLoopWarningSchema),
  strengthBrief: z
    .object({
      asOfDate: isoDateSchema,
      window4w: z.object({
        sessionCount: z.number().int(),
        totalDurationMin: z.number().int(),
        totalLoadProxy: z.number(),
        sessionsPerWeek: z.number(),
      }),
      window12w: z.object({
        sessionCount: z.number().int(),
        totalDurationMin: z.number().int(),
        totalLoadProxy: z.number(),
        sessionsPerWeek: z.number(),
      }),
      recentSessions: z
        .array(
          z.object({
            activityId: z.guid(),
            activityName: z.string(),
            activityType: z.string(),
            sessionDate: isoDateSchema,
            durationMin: z.number().int().nullable().optional(),
            trainingLoad: z.number().nullable().optional(),
          }),
        )
        .default([]),
      trend: z.string(),
      trendReason: z.string(),
    })
    .optional(),
  walkingBrief: z
    .object({
      asOfDate: isoDateSchema,
      window4w: z.object({
        sessionCount: z.number().int(),
        totalDistanceM: z.number(),
        totalDurationMin: z.number().int(),
        sessionsPerWeek: z.number(),
      }),
      window12w: z.object({
        sessionCount: z.number().int(),
        totalDistanceM: z.number(),
        totalDurationMin: z.number().int(),
        sessionsPerWeek: z.number(),
      }),
      recentSessions: z
        .array(
          z.object({
            activityId: z.guid(),
            activityName: z.string(),
            activityType: z.string(),
            sessionDate: isoDateSchema,
            durationMin: z.number().int().nullable().optional(),
            distanceM: z.number().nullable().optional(),
          }),
        )
        .default([]),
      trend: z.string(),
      trendReason: z.string(),
    })
    .optional(),
  breathworkBrief: z
    .object({
      asOfDate: isoDateSchema,
      window4w: z.object({
        sessionCount: z.number().int(),
        totalDurationMin: z.number().int(),
        sessionsPerWeek: z.number(),
      }),
      window12w: z.object({
        sessionCount: z.number().int(),
        totalDurationMin: z.number().int(),
        sessionsPerWeek: z.number(),
      }),
      recentSessions: z
        .array(
          z.object({
            activityId: z.guid(),
            activityName: z.string(),
            activityType: z.string(),
            sessionDate: isoDateSchema,
            durationMin: z.number().int().nullable().optional(),
          }),
        )
        .default([]),
      trend: z.string(),
      trendReason: z.string(),
    })
    .optional(),
  // Batch 343: a plan block covers today; false is "No plan loaded". Absent from an older
  // server.
  planLoaded: z.boolean().nullable().optional(),
  // Batch 323: his next plan is drafted and waiting for him, from his taper week and once
  // his plan has ended, until he accepts or declines it. Absent from an older server.
  nextPlan: z
    .object({
      planName: z.string().min(1),
      startDate: isoDateSchema,
      endDate: isoDateSchema,
    })
    .nullable()
    .optional(),
  // Batch 326: one intervals.icu account carries every ride, so the day says once whether
  // they reach Zwift. Absent from an older server, which keeps today's words.
  zwiftRail: dailyLoopZwiftRailSchema.nullable().optional(),
  // Batch 336: a ramp test's result waiting for his decision. Absent from an older server.
  ftpTest: dailyLoopFtpTestSchema.nullable().optional(),
  // Batch 370.3: Home asks "Any new medicines?" once a quarter.
  medicinesQuestion: z.boolean().nullable().optional(),
});

export const dailyLoopEnvelopeSchema = z.object({
  data: dailyLoopSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const workoutDeliveryStatusSchema = z.enum(['proposed', 'approved', 'pushed', 'failed']);

export const workoutDeliveryProposalSchema = z.object({
  id: z.guid(),
  userId: z.guid(),
  plannedWorkoutId: z.guid().nullable(),
  plannedWorkoutVersion: z.number().int(),
  workoutDate: isoDateSchema,
  provider: z.string().min(1),
  status: workoutDeliveryStatusSchema,
  proposedAtUtc: isoDateTimeSchema,
  approvedAtUtc: isoDateTimeSchema.nullable(),
  approvedByProfileId: z.guid().nullable(),
  pushedAtUtc: isoDateTimeSchema.nullable(),
  intervalsEventId: z.string().nullable(),
  structuredWorkoutIr: jsonObjectSchema.default({}),
  intervalsPayload: jsonObjectSchema.default({}),
  zwoXml: z.string(),
  lastError: z.string().nullable(),
});

export const workoutDeliveryEnvelopeSchema = z.object({
  data: z.object({ proposals: z.array(workoutDeliveryProposalSchema) }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const weekAheadWorkoutSchema = z.object({
  plannedWorkoutId: z.guid(),
  workoutDate: isoDateSchema,
  version: z.number().int(),
  title: z.string().min(1),
  workoutType: z.string().min(1),
  status: z.string().min(1),
  plannedDurationMin: z.number().int().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  deliverable: z.boolean(),
  proposal: workoutDeliveryProposalSchema.nullable(),
});

export const weekAheadDaySchema = z.object({
  date: isoDateSchema,
  activities: z.array(planActivitySchema).default([]),
});

export const weekAheadEnvelopeSchema = z.object({
  data: z.object({
    startDate: isoDateSchema,
    days: z.number().int(),
    workouts: z.array(weekAheadWorkoutSchema),
    dayActivities: z.array(weekAheadDaySchema).default([]),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const holidayWindowSchema = z.object({
  startDate: isoDateSchema,
  endDate: isoDateSchema,
  pausedAtUtc: z.string().min(1),
  resumedAtUtc: z.string().nullable(),
  isActive: z.boolean(),
});

export const holidayEnvelopeSchema = z.object({
  data: z.object({
    windows: z.array(holidayWindowSchema),
    activeWindow: holidayWindowSchema.nullable(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const pauseInputSchema = z.object({
  startDate: isoDateSchema,
  endDate: isoDateSchema,
});

export const pauseEnvelopeSchema = z.object({
  data: z.object({
    window: holidayWindowSchema,
    skippedCount: z.number().int(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const resumeEnvelopeSchema = z.object({
  data: z.object({
    window: holidayWindowSchema,
    // Batch 290: resume restores the sessions the pause skipped from the return
    // day on. Optional so this build still parses an API that predates it.
    restoredCount: z.number().int().optional(),
    cancelled: z.boolean().optional(),
    // Deprecated (Batch 290): resume no longer regenerates a block; the API sends
    // "Your plan" and 0 so an older web build still parses the response.
    continuationLabel: z.string().min(1),
    regeneratedCount: z.number().int(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- Batch 16: app-generated 13-week blocks -------------------------------

export const generatedBlockWorkoutSchema = z.object({
  // Batch 324: the session's id, which survives a move; a change names it. The API gives
  // every waiting draft's sessions one, so it is absent only on an old accepted plan.
  id: z.string().min(1).optional(),
  dayOffset: z.number().int(),
  // Batch 323: which of a day's sessions (his Saturday carries the ride and strength) and
  // what kind it is. Absent on a draft made before it, which has one session a day.
  slot: z.number().int().nonnegative().optional(),
  kind: z.string().optional(),
  workoutDate: isoDateSchema,
  title: z.string().min(1),
  workoutType: z.string().min(1),
  plannedDurationMin: z.number().int().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  structuredWorkout: jsonObjectSchema.default({}),
});

export const generatedBlockWeekSchema = z.object({
  weekNumber: z.number().int().positive(),
  blockType: z.string().min(1),
  label: z.string().min(1),
  focus: z.string().optional(),
  startDate: isoDateSchema,
  endDate: isoDateSchema,
  totalMin: z.number().int().optional(),
  workouts: z.array(generatedBlockWorkoutSchema),
});

export const blockProgressionProposalSchema = z.object({
  status: z.string().min(1),
  source: z.string().min(1),
  currentFtpWatts: z.number().int().positive(),
  recommendedFtpWatts: z.number().int().positive(),
  ftpChangeWatts: z.number().int(),
  focus: z.string().min(1),
  structuralNudge: z.string().nullable().optional(),
  summary: z.string().min(1),
  evidence: z.array(z.string()).default([]),
  outcome: jsonObjectSchema.default({}),
});

// Batch 324: each kind of session's weekday in his week, Monday 0.
export const planDayKeys = [
  'strengthA',
  'vo2',
  'zone2',
  'sweetSpot',
  'rest',
  'sprints',
  'strengthB',
  'longRide',
] as const;
const weekdayNumberSchema = z.number().int().min(0).max(6);
export const planDaysSchema = z.object({
  strengthA: weekdayNumberSchema,
  vo2: weekdayNumberSchema,
  zone2: weekdayNumberSchema,
  sweetSpot: weekdayNumberSchema,
  rest: weekdayNumberSchema,
  sprints: weekdayNumberSchema,
  strengthB: weekdayNumberSchema,
  longRide: weekdayNumberSchema,
});

export const planChangeLogEntrySchema = z.object({
  revision: z.number().int().positive(),
  atUtc: z.string().min(1),
  by: z.string().min(1),
  summary: z.string().min(1),
  change: jsonObjectSchema,
});

// The closed list of changes (`services/plan_changes.py`), one shape per kind.
export const planChangeSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('days'), days: planDaysSchema }),
  z.object({ kind: z.literal('start'), startDate: isoDateSchema }),
  z.object({
    kind: z.literal('intervals'),
    session: z.string().min(1),
    repeat: z.number().int(),
    workSec: z.number().int(),
    workPct: z.number().int(),
    restSec: z.number().int(),
    restPct: z.number().int(),
  }),
  z.object({ kind: z.literal('minutes'), session: z.string().min(1), minutes: z.number().int() }),
  z.object({ kind: z.literal('title'), session: z.string().min(1), title: z.string().min(1) }),
  z.object({ kind: z.literal('move'), session: z.string().min(1), toDate: isoDateSchema }),
  z.object({ kind: z.literal('remove'), session: z.string().min(1) }),
  z.object({
    kind: z.literal('add'),
    date: isoDateSchema,
    sessionType: z.enum(['zone2', 'easy', 'long', 'strength_a', 'strength_b']),
    minutes: z.number().int().nullable().optional(),
  }),
  z.object({ kind: z.literal('reset') }),
]);

export const blockChangeInputSchema = z.object({
  change: planChangeSchema,
  expectedRevision: z.number().int().nonnegative().nullable().optional(),
});

// What the builder offers on each session: a minutes range, its interval set's five
// numbers, or the words for why it stays as it is.
export const sessionEditsSchema = z.object({
  minutes: z.object({ min: z.number().int(), max: z.number().int() }).nullable(),
  intervals: z
    .object({
      repeat: z.number().int(),
      workSec: z.number().int(),
      workPct: z.number().int(),
      restSec: z.number().int(),
      restPct: z.number().int(),
      label: z.string(),
      matchingSets: z.number().int().min(1),
    })
    .nullable(),
  fixed: z.string().nullable(),
});

export const generatedBlockDraftSchema = z.object({
  status: z.enum(['draft', 'locked']),
  framework: z.string().min(1),
  startDate: isoDateSchema,
  endDate: isoDateSchema,
  ftpWatts: z.number().int().positive(),
  athleteName: z.string().min(1),
  generatedAtUtc: z.string().min(1),
  lockedAtUtc: z.string().nullable(),
  progressionProposal: blockProgressionProposalSchema.nullable().optional(),
  // Batch 323: the next plan's name ("Plan No. 3") and its "why this plan" note, built
  // from his last plan. Absent on a draft made before it.
  planName: z.string().nullable().optional(),
  planNumber: z.number().int().nullable().optional(),
  whyThisPlan: z.array(z.string()).optional(),
  // Batch 324: his days (each kind's weekday, Monday 0), the revision each change raises,
  // the change log, and what the plan was built from.
  days: planDaysSchema.optional(),
  revision: z.number().int().nonnegative().optional(),
  changes: z.array(planChangeLogEntrySchema).optional(),
  basis: z
    .object({
      previousPlan: z.string().nullable().optional(),
      longestWeekMin: z.number().int().nullable().optional(),
    })
    .loose()
    .optional(),
  weeks: z.array(generatedBlockWeekSchema),
});

export const planComparisonSchema = z.object({
  test: z.object({ asProposed: z.string().nullable(), yourPlan: z.string().nullable() }),
  vo2Sessions: z.array(z.object({
    week: z.number().int(),
    asProposed: z.string().nullable(),
    yourPlan: z.string().nullable(),
  })),
  recoveryWeeks: z.array(z.object({
    week: z.number().int(),
    asProposed: z.number().int().nullable(),
    yourPlan: z.number().int().nullable(),
  })),
});

export const planChangePreviewEnvelopeSchema = z.object({
  data: z.object({ summaries: z.array(z.string()), cautions: z.array(z.string()) }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const blockGeneratorEnvelopeSchema = z.object({
  data: z.object({
    draft: generatedBlockDraftSchema.nullable(),
    canGenerate: z.boolean(),
    // Batch 324: what the builder offers on a waiting draft; empty otherwise.
    sessionEdits: z.record(z.string(), sessionEditsSchema).default({}),
    startOptions: z.array(isoDateSchema).default([]),
    sessionChangesSinceRebuild: z.number().int().nonnegative().default(0),
    weeksOverLongest: z.array(z.number().int()).default([]),
    planComparison: planComparisonSchema.nullable().optional(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const generateBlockInputSchema = z.object({
  startDate: isoDateSchema.nullable().optional(),
  ftpWatts: z.number().int().positive().nullable().optional(),
});

export const refineBlockInputSchema = z.object({
  weekNumber: z.number().int().positive(),
  dayOffset: z.number().int().nonnegative(),
  slot: z.number().int().nonnegative().optional(),
  title: z.string().min(1).nullable().optional(),
  workoutType: z.string().min(1).nullable().optional(),
  plannedDurationMin: z.number().int().positive().nullable().optional(),
  intensityTarget: z.string().nullable().optional(),
  structuredWorkout: jsonObjectSchema.nullable().optional(),
});

export const blockLockEnvelopeSchema = z.object({
  data: z.object({
    blocksCreated: z.number().int(),
    workoutsWritten: z.number().int(),
    startDate: isoDateSchema,
    endDate: isoDateSchema,
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- Weekly & monthly deep reviews (Batch 20) ---

export const reviewPeriodSchema = z.enum(['weekly', 'monthly']);

export const reviewTrendEvidenceSchema = z.object({
  metricKey: z.string(),
  firstHalfMean: z.number().nullable(),
  secondHalfMean: z.number().nullable(),
  delta: z.number().nullable(),
  firstHalfCount: z.number().int(),
  secondHalfCount: z.number().int(),
  minAbsoluteDelta: z.number(),
  trend: z.string(),
});

export const reviewRollupSchema = z.object({
  coverage: z.object({
    expectedDays: z.number().int(),
    sleepNights: z.number().int(),
    sleepMissingDays: z.number().int(),
    recoveryDays: z.number().int(),
    recoveryMissingDays: z.number().int(),
    morningVerdictDays: z.number().int(),
    morningVerdictMissingDays: z.number().int(),
    thermalNights: z.number().int(),
    thermalMissingDays: z.number().int(),
    activityCount: z.number().int(),
    plannedCount: z.number().int(),
    adherenceCapturedCount: z.number().int(),
    coverageStatus: z.string(),
  }),
  sleep: z.object({
    nights: z.number().int(),
    avgScore: z.number().nullable(),
    avgAgeAdjustedScore: z.number().nullable(),
    avgDurationMin: z.number().nullable(),
    avgDeepMin: z.number().nullable(),
    avgRemMin: z.number().nullable(),
    trend: z.string(),
    trendEvidence: reviewTrendEvidenceSchema,
  }),
  recovery: z.object({
    days: z.number().int(),
    avgHrvMs: z.number().nullable(),
    avgReadiness: z.number().nullable(),
    avgRestingHrBpm: z.number().nullable(),
    avgBodyBatteryCharged: z.number().nullable(),
    trend: z.string(),
    trendEvidence: reviewTrendEvidenceSchema,
  }),
  trainingLoad: z.object({
    activityCount: z.number().int(),
    totalLoad: z.number(),
    totalDurationMin: z.number().int(),
    byType: z.record(z.string(), z.number()),
  }),
  adherence: z.object({
    plannedCount: z.number().int(),
    capturedCount: z.number().int(),
    statusCounts: z.record(z.string(), z.number()),
    sourceState: z.string(),
    zeroInterpretation: z.string().nullable(),
  }),
  verdicts: z.object({
    green: z.number().int(),
    amber: z.number().int(),
    red: z.number().int(),
    total: z.number().int(),
  }),
  thermal: z.object({
    nights: z.number().int(),
    // Indoor peaks are measured over the hours Mark was recorded asleep
    // (Batch 268). Before that they were 24-hour maxima, so an afternoon in an
    // empty house was reported to him as his bedroom.
    avgIndoorPeakC: z.number().nullable(),
    // Outdoor. Was `avgOvernightLowC`, which the 20 Sep 2026 review narrated as
    // his bedroom; the key now says which side of the window it came from.
    avgOutdoorOvernightLowC: z.number().nullable(),
    disruptionNights: z.number().int(),
    indoorPeakSource: z.object({
      sleepWindowNights: z.number().int(),
      clockFallbackNights: z.number().int(),
      meaning: z.string(),
    }),
    // Batch 273.2: the working behind avgIndoorPeakC and disruptionNights.
    provenance: z.array(z.unknown()).default([]),
  }),
});

export const storedReviewSchema = z.object({
  analysisId: z.guid(),
  generatedAtUtc: z.string().min(1),
  modelName: z.string().nullable(),
  promptVersion: z.string(),
  markdown: z.string(),
  feedback: feedbackSchema.nullable().optional(),
});

// Batch 274: Mark's disputes. A contest names a figure and keeps the working the
// app showed; a dissent records his disagreement with a day's verdict.
export const disputeSchema = z.object({
  id: z.guid(),
  kind: z.enum(['figure', 'verdict']),
  analysisId: z.guid().nullable(),
  subjectDate: isoDateSchema,
  figure: z.string().nullable(),
  label: z.string().nullable(),
  verdict: z.string().nullable(),
  reason: z.string(),
  createdAtUtc: isoDateTimeSchema,
});
export type Dispute = z.infer<typeof disputeSchema>;

export const disputeEnvelopeSchema = z.object({
  data: disputeSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const reviewEnvelopeSchema = z.object({
  data: z.object({
    period: reviewPeriodSchema,
    periodStart: isoDateSchema,
    periodEnd: isoDateSchema,
    dayCount: z.number().int(),
    rollup: reviewRollupSchema,
    strength: z.object({
      trend: z.string(),
      trendReason: z.string(),
      sessions4w: z.number().int(),
      sessionsPerWeek4w: z.number(),
      // Batch 415: his dumbbell sessions and his circuits, counted apart. Absent from an
      // older server.
      loadedSessions4w: z.number().int().optional(),
      circuitSessions4w: z.number().int().optional(),
      sessions12w: z.number().int(),
      sourceState: z.string(),
      zeroInterpretation: z.string().nullable(),
    }),
    insights: z.object({
      ftpDriftStatus: z.string(),
      earlyWarningStatus: z.string(),
      earlyWarningFired: z.boolean(),
    }),
    review: storedReviewSchema.nullable(),
    // Batch 274: the days in this period Mark disagreed with the verdict.
    dissents: z.array(disputeSchema).default([]),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- Year-on-year & seasonal trends (Batch 21) ---

export const trendBucketSchema = z.enum(['month', 'season']);

export const trendMetricSummarySchema = z.object({
  metricKey: z.string(),
  label: z.string(),
  sampleCount: z.number().int(),
  excludedCount: z.number().int(),
  mean: z.number().nullable(),
  median: z.number().nullable(),
  min: z.number().nullable(),
  max: z.number().nullable(),
});

export const trendWindowSchema = z.object({
  bucket: trendBucketSchema,
  key: z.string(),
  label: z.string(),
  start: isoDateSchema,
  end: isoDateSchema,
  sampleDays: z.number().int(),
  metrics: z.array(trendMetricSummarySchema),
});

export const trendsSeasonalEnvelopeSchema = z.object({
  data: z.object({
    bucket: trendBucketSchema,
    windows: z.array(trendWindowSchema),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const yearOnYearMetricSchema = z.object({
  metricKey: z.string(),
  label: z.string(),
  currentMean: z.number().nullable(),
  priorMean: z.number().nullable(),
  delta: z.number().nullable(),
  pctChange: z.number().nullable(),
  currentSampleCount: z.number().int(),
  priorSampleCount: z.number().int(),
  status: z.string(),
});

export const yearOnYearSchema = z.object({
  bucket: trendBucketSchema,
  status: z.string(),
  currentKey: z.string().nullable(),
  priorKey: z.string().nullable(),
  currentLabel: z.string().nullable(),
  priorLabel: z.string().nullable(),
  metrics: z.array(yearOnYearMetricSchema),
  reasons: z.array(z.string()),
});

export const trendsYearOnYearEnvelopeSchema = z.object({
  data: yearOnYearSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const storedTrendNarrativeSchema = z.object({
  generatedAtUtc: z.string().min(1),
  modelName: z.string().nullable(),
  promptVersion: z.string(),
  markdown: z.string(),
});

export const trendsNarrativeEnvelopeSchema = z.object({
  data: z.object({
    bucket: trendBucketSchema,
    targetKey: z.string(),
    subjectDate: isoDateSchema,
    yearOnYear: yearOnYearSchema,
    recentWindows: z.array(trendWindowSchema),
    status: z.string(),
    narrative: storedTrendNarrativeSchema.nullable(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- Hypothesis evaluation (Batch 22) ---

export const experimentStatusSchema = z.enum(['active', 'paused', 'concluded']);

export const experimentOutSchema = z.object({
  id: z.guid(),
  title: z.string(),
  hypothesis: z.string(),
  status: experimentStatusSchema,
  startDate: isoDateSchema.nullable(),
  endDate: isoDateSchema.nullable(),
  successCriteria: jsonObjectSchema.default({}),
  observations: jsonObjectSchema.default({}),
});

export const experimentListEnvelopeSchema = z.object({
  data: z.array(experimentOutSchema),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const experimentEnvelopeSchema = z.object({
  data: experimentOutSchema,
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

export const evaluationRecommendationSchema = z.enum(['supported', 'refuted', 'inconclusive']);

export const storedEvaluationSchema = z.object({
  generatedAtUtc: z.string().min(1),
  subjectDate: isoDateSchema,
  recommendation: evaluationRecommendationSchema.nullable(),
  markdown: z.string(),
});

// Batch 385: the words the Experiments page shows for an evaluation. `reasons` and `evidence`
// stay on the response for the coach's tools and are never rendered. `plain` is optional so a
// web build that lands a moment before the API reads as "nothing to say", not as an error.
export const plainEvaluationSchema = z.object({
  outcomeLabel: z.string().nullable(),
  summary: z.string().nullable(),
  details: z.array(z.object({ label: z.string(), value: z.string() })),
});

export const experimentEvaluationEnvelopeSchema = z.object({
  data: z.object({
    experimentId: z.guid(),
    title: z.string(),
    status: experimentStatusSchema,
    slug: z.string().nullable(),
    kind: z.string(),
    evaluationStatus: z.string(),
    recommendation: evaluationRecommendationSchema.nullable(),
    sampleCount: z.number().int(),
    windowStart: isoDateSchema.nullable(),
    windowEnd: isoDateSchema.nullable(),
    evidence: jsonObjectSchema.default({}),
    reasons: z.array(z.string()),
    canConclude: z.boolean(),
    plain: plainEvaluationSchema.optional(),
    stored: storedEvaluationSchema.nullable(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- Auto-generated handover-doc export (Batch 23) ---

export const storedHandoverSchema = z.object({
  generatedAtUtc: z.string().min(1),
  modelName: z.string().nullable(),
  promptVersion: z.string(),
  markdown: z.string(),
});

export const handoverEnvelopeSchema = z.object({
  data: z.object({
    subjectDate: isoDateSchema,
    // The assembled retained-state packet is deliberately freeform — it composes
    // KB, plan, baselines, reviews, trends, experiments and the strength brief.
    packet: jsonObjectSchema.default({}),
    markdown: z.string(),
    export: storedHandoverSchema.nullable(),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});

// --- What's changed (Batch 393, G14 stage 5, Decision #529) ---
// Every fix the app made to itself. Every sentence is the API's fixed wording
// (apps/api/src/services/whats_changed.py), never a model's text.

export const whatsChangedEntrySchema = z.object({
  id: z.guid(),
  date: z.string().min(1),
  what: z.string().min(1),
  why: z.string().min(1),
  undone: z.string().min(1).nullable(),
  shippedUtc: isoDateTimeSchema,
});

export const whatsChangedEnvelopeSchema = z.object({
  data: z.object({
    title: z.string().min(1),
    intro: z.string().min(1),
    empty: z.string().min(1),
    entries: z.array(whatsChangedEntrySchema),
  }),
  meta: apiMetaSchema,
  errors: z.array(apiErrorSchema),
});
