from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "index.html").read_text(encoding="utf-8")
APP_SOURCE = (ROOT / "app.py").read_text(encoding="utf-8")


class ParlayAutomaticHistoryTests(unittest.TestCase):
    def test_best_effort_is_removed_from_automatic_ui(self):
        self.assertNotIn('id="best-effort-mode"', HTML)
        self.assertIn("best_effort:false", HTML)

    def test_missing_history_uses_espn_not_sportapi_automatically(self):
        self.assertIn("autoTopUpHistoryForFixtures(data)", HTML)
        self.assertIn("/api/espn/history-sync?", HTML)
        self.assertIn("providerRequest('/api/espn/history-sync?", HTML)
        auto_function = HTML.split("async function autoTopUpHistoryForFixtures(analysis){", 1)[1].split(
            "const sportApiFixturesMessage=", 1
        )[0]
        self.assertNotIn("sportApiRequest(", auto_function)
        self.assertNotIn("/api/sportapi/", auto_function)
        self.assertIn("No se consultó SportAPI.ai", auto_function)

    def test_automatic_espn_merge_deduplicates_games_and_stats(self):
        self.assertIn("persistEspnHistoryWithoutDuplicates", HTML)
        self.assertIn("gameSignature", HTML)
        self.assertIn("existingStatKeys", HTML)
        self.assertIn("bea-v20-espn-history:", HTML)

    def test_automatic_history_sync_is_chunked_and_resumable(self):
        self.assertIn("bea-v20-espn-history-sync-job-v1", HTML)
        self.assertIn("CHUNK_DAYS=28", HTML)
        self.assertIn("max_games_per_league:String(job.maxGamesPerChunk)", HTML)
        self.assertIn("await persistEspnHistoryWithoutDuplicates(data)", HTML)
        self.assertIn("start_date:range.start", HTML)
        self.assertIn("end_date:range.end", HTML)
        self.assertIn("Reanudar sincronización", HTML)
        self.assertIn("completedChunks", HTML)

    def test_automatic_history_resume_uses_saved_chunk_progress(self):
        self.assertIn("runSavedHistorySyncJob", HTML)
        self.assertIn("localStorage.setItem(ESPN_SYNC_JOB_KEY", HTML)
        self.assertIn("localStorage.getItem(ESPN_SYNC_JOB_KEY)", HTML)

    def test_automatic_search_retries_after_new_team_boxscores(self):
        self.assertIn("if(updated.teamStatsRows>0)", HTML)
        self.assertIn("data=await requestRecommendation(games,teamStats,calibration.calibration_id)", HTML)
        self.assertIn("minimum_history_games:12", HTML)

    def test_automatic_sync_requires_actual_fixture_team_history_deficit(self):
        auto_function = HTML.split("async function autoTopUpHistoryForFixtures(analysis){", 1)[1].split(
            "const sportApiFixturesMessage=", 1
        )[0]
        self.assertIn("Number(item.home_history_games??minimum)<minimum", auto_function)
        self.assertIn("Number(item.away_history_games??minimum)<minimum", auto_function)
        self.assertNotIn("fallbackDeficitLabels", auto_function)
        self.assertNotIn("hasShortHistory&&!deficits.length", auto_function)

    def test_calibration_top_up_targets_only_current_fixture_teams(self):
        backtest_flow = HTML.split("const refreshHistoryBeforeCalibration=async report=>{", 1)[1].split(
            "const showCalibrationBlock=", 1
        )[0]
        self.assertIn("fixtureRows.filter", backtest_flow)
        self.assertIn("inWindow.slice(0,40)", backtest_flow)
        self.assertIn("if(deficits.length>=12)break", backtest_flow)
        self.assertIn("const compAudit=byCompetition.get(autoCompetitionKey(competition))", backtest_flow)
        self.assertIn("autoTopUpHistoryForFixtures({", backtest_flow)
        self.assertIn("history_deficit_examples:deficits", backtest_flow)
        self.assertNotIn("Object.entries(audit).flatMap", backtest_flow)

    def test_network_retry_wraps_backtest_recommendation_and_espn_sync(self):
        self.assertIn("async function fetchWithNetworkRetry(url,options={},maxAttempts=3)", HTML)
        self.assertIn("if(![502,503,504].includes(response.status)", HTML)
        self.assertIn("Se puede reintentar sin perder los lotes ya guardados", HTML)
        self.assertIn("fetchWithNetworkRetry(base+'/api/backtest'", HTML)
        self.assertIn("fetchWithNetworkRetry(base+'/api/parlay/recommend'", HTML)
        self.assertIn("providerRequest('/api/espn/history-sync?'+query)", HTML)

    def test_saved_legacy_sync_is_not_resumed_automatically(self):
        auto_function = HTML.split("async function autoTopUpHistoryForFixtures(analysis){", 1)[1].split(
            "const sportApiFixturesMessage=", 1
        )[0]
        self.assertIn("if(existingJob){", auto_function)
        self.assertIn("No se reanudó automáticamente", auto_function)
        pending_job_flow = auto_function.split("if(existingJob){", 1)[1].split(
            "if(!selected.length){", 1
        )[0]
        self.assertNotIn("runSavedHistorySyncJob()", pending_job_flow)

    def test_manual_bookmaker_ui_runs_calibration_and_sends_calibration_id(self):
        manual_flow = HTML.split("document.getElementById('build-bookmaker-parlay')", 1)[1].split(
            "let lastLocalPreview=", 1
        )[0]
        self.assertIn("fetchWithNetworkRetry(base+'/api/backtest'", manual_flow)
        self.assertIn("calibrationReady=Boolean(calibration.calibration_gate?.ready)", manual_flow)
        self.assertIn("se continuará en modo exploratorio", manual_flow)
        self.assertNotIn("if(!calibration.calibration_gate?.ready)", manual_flow)
        self.assertIn("calibration_id:calibration.calibration_id", manual_flow)
        self.assertIn("r.house==='GanamosVIP'||r.house==='Azar247'", manual_flow)
        self.assertIn("calibration_id:calibration.calibration_id", manual_flow)

    def test_calibration_discovers_upcoming_espn_fixtures_without_odds_provider(self):
        refresh_flow = HTML.split("const refreshHistoryBeforeCalibration=async report=>{", 1)[1].split(
            "const showCalibrationBlock=", 1
        )[0]
        self.assertIn("providerRequest('/api/espn/fixtures?'+scheduleQuery)", refresh_flow)
        self.assertIn("key:'dataset:fixtures:'+fixtureId", refresh_flow)
        self.assertIn("type:'fixtures'", refresh_flow)
        self.assertIn("competitions:\"NBA,NBA G League,NBL,WNBA,NCAA Division I Men's Basketball,NCAA Division I Women's Basketball\"", refresh_flow)

    def test_backtest_backfill_uses_the_older_400_day_window_for_an_800_day_history(self):
        backfill_flow = HTML.split("async function autoBackfillHistoryForCalibration(report){", 1)[1].split(
            "async function autoTopUpHistoryForFixtures", 1
        )[0]
        self.assertIn("Object.entries(audit)", backfill_flow)
        self.assertIn("ncaadivision1men", backfill_flow)
        self.assertIn("ncaadivision1women", backfill_flow)
        self.assertIn("const selected=candidates.slice(0,1)", backfill_flow)
        self.assertIn("historyMode:'backtest_older_window'", backfill_flow)
        self.assertIn("new Date(Date.now()-HISTORY_RECENT_WINDOW_DAYS*86400000)", backfill_flow)
        self.assertIn("noGrowthStopAfter:9", backfill_flow)
        self.assertIn("HISTORY_RECENT_WINDOW_DAYS=400", HTML)
        self.assertIn("HISTORY_LOOKBACK_DAYS = 800", APP_SOURCE)

    def test_automatic_history_sync_is_one_competition_and_stops_empty_batches(self):
        auto_function = HTML.split("async function autoTopUpHistoryForFixtures(analysis){", 1)[1].split(
            "const sportApiFixturesMessage=", 1
        )[0]
        self.assertIn("const selected=candidates.slice(0,1)", auto_function)
        self.assertIn("const deferred=candidates.slice(1)", auto_function)
        self.assertIn("job.noGrowthChunks>=Number(job.noGrowthStopAfter||2)", HTML)
        self.assertIn("noDataStoppedCompetitions", HTML)

    def test_saved_sync_can_be_cancelled_without_clearing_imported_history(self):
        self.assertIn('id="espn-sync-cancel-button"', HTML)
        cancel_flow = HTML.split("id=\"espn-sync-cancel-button\"", 1)[1].split(
            "async function autoTopUpHistoryForFixtures", 1
        )[0]
        self.assertIn("localStorage.removeItem(ESPN_SYNC_JOB_KEY)", cancel_flow)
        self.assertIn("renderEspnSyncProgress(null)", cancel_flow)
        self.assertIn("espnSyncCancelRequested=true", cancel_flow)
        self.assertIn("Se detendrá al terminar el lote actual", cancel_flow)
        self.assertIn("if(espnSyncCancelRequested)", HTML)
        self.assertNotIn("delete database", cancel_flow.lower())

    def test_automatic_sync_does_not_repeat_recently_synced_team_batches(self):
        auto_function = HTML.split("async function autoTopUpHistoryForFixtures(analysis){", 1)[1].split(
            "const sportApiFixturesMessage=", 1
        )[0]
        self.assertIn("const dueTeams=teamKeys.filter(team=>", auto_function)
        self.assertIn("const due=dueTeams.length>0", auto_function)
        self.assertIn("targetTeams:dueTeams", auto_function)


if __name__ == "__main__":
    unittest.main()
