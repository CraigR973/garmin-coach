import { isBikeWorkout } from '@/hooks/useDailyPhase';
import { type DailyLoopData } from '@/hooks/useDailyLoop';

type TodayAction = NonNullable<DailyLoopData['morningAnalysis']>['todayActions'][number];
type TodayWorkout = DailyLoopData['plannedWorkouts'][number];

/** The kinds that decide how, or on which day, a hard session is ridden. */
export const RIDE_CHOICE_KINDS: ReadonlySet<TodayAction['kind']> = new Set([
  'apply_swap',
  'approve_ride',
  'pick_ride',
]);

/** A choice Home puts in front of him before he has opened the brief: a tired morning's
 *  pick (Batch 306), or the move today's call recommends (Batch 415). An eased ride alone
 *  waits for the brief, as before. */
export function hasOpenRideChoice(visible: readonly TodayAction[]): boolean {
  return visible.some((action) => action.kind === 'pick_ride' || action.kind === 'apply_swap');
}

export function visibleTodayActions(
  actions: readonly TodayAction[],
  workouts: readonly TodayWorkout[],
): TodayAction[] {
  return actions.filter((action) => {
    // Batch 306: a tired morning's pick is offered on the same pending change as an
    // eased ride, so it leaves the list the moment he has picked one.
    if (action.kind === 'approve_ride' || action.kind === 'pick_ride') {
      const workout = workouts.find((item) => item.id === action.plannedWorkoutId);
      return (
        Boolean(workout?.delivery?.changed) &&
        workout?.status !== 'completed' && workout?.status !== 'skipped' &&
        isBikeWorkout(workout?.workoutType ?? null) &&
        Boolean(action.plannedWorkoutId) &&
        (action.kind === 'approve_ride' || (action.choices?.length ?? 0) > 0)
      );
    }

    if (action.kind === 'apply_swap') {
      // Batch 335: a move already taken leaves the list. Batch 415: the server says when it
      // can no longer be taken (`open_move_offer`). This list holds only today's sessions,
      // so asking for the session in it dropped every move for a later day.
      const workout = workouts.find((item) => item.id === action.plannedWorkoutId);
      return (
        Boolean(action.plannedWorkoutId && action.targetDate) &&
        workout?.status !== 'completed' &&
        workout?.status !== 'skipped'
      );
    }

    return true;
  });
}
