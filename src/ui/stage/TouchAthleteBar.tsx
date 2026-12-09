import { t } from '../../i18n';
import { Button } from '../kit';

export interface TouchAthleteBarProps {
  /** True while the next touch on the video picks the athlete. */
  picking: boolean;
  onStart: () => void;
  onCancel: () => void;
}

/**
 * "Touch the athlete", when the app followed someone else: a small button over the video, then the instruction while the next touch
 * on the video picks the person to follow (see `touchedTrack`).
 */
export function TouchAthleteBar({ picking, onStart, onCancel }: TouchAthleteBarProps) {
  if (!picking) {
    return (
      <div className="calbar calbar--compact" data-stage-control>
        <Button variant="ghost" size="sm" onClick={onStart}>
          {t('touch.start')}
        </Button>
      </div>
    );
  }
  return (
    <div className="calbar" role="group" aria-label={t('touch.group')} data-stage-control>
      <p className="calbar__text">{t('touch.instruction')}</p>
      <div className="calbar__actions">
        <Button variant="ghost" size="sm" onClick={onCancel}>
          {t('common.cancel')}
        </Button>
      </div>
    </div>
  );
}
