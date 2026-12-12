(() => {
  'use strict';
  const mount = document.getElementById('voice-commands-mount');
  if (!mount || !window.TotoUI) return;
  const { el, sendRobotAction, setToast } = window.TotoUI;

  const COMMANDS = [["step_forward_tiny","motion","tiny step forward","nav"],["step_forward_far","motion","big step forward","nav"],["step_back_tiny","motion","tiny step back","nav"],["step_back_far","motion","big step back","nav"],["nudge_left","motion","nudge left","nav"],["nudge_right","motion","nudge right","nav"],["quarter_turn_left","motion","quarter turn left","nav"],["quarter_turn_right","motion","quarter turn right","nav"],["full_spin_360","motion","do a 360","choreo"],["spin_twice","motion","spin twice","choreo"],["zigzag_drive","motion","zigzag drive","choreo"],["figure_eight_drive","motion","figure eight","choreo"],["square_patrol","motion","square patrol","nav"],["circle_left","motion","circle left","choreo"],["circle_right","motion","circle right","choreo"],["creep_forward","motion","creep forward","nav"],["sprint_forward","motion","sprint forward","nav"],["brake_check","motion","brake check","choreo"],["wiggle_wheels","motion","wiggle wheels","choreo"],["park_here","motion","park right here","choreo"],["neck_tilt_left","neck","tilt head left","v14_tilt"],["neck_tilt_right","neck","tilt head right","v14_tilt"],["neck_look_ceiling","neck","look at the ceiling","kinect_tilt"],["neck_look_floor","neck","look at the ground","kinect_tilt"],["neck_peek_left","neck","peek left","choreo"],["neck_peek_right","neck","peek right","choreo"],["neck_nod_slow","neck","slow nod","choreo"],["neck_nod_fast","neck","fast nod","choreo"],["neck_shake_slow","neck","shake head slowly","choreo"],["neck_curious_lean","neck","curious lean","choreo"],["neck_shy_tuck","neck","act shy","choreo"],["neck_proud_lift","neck","stand proud","choreo"],["neck_scan_sweep","neck","neck sweep","choreo"],["neck_stretch_tall","neck","big stretch","choreo"],["neck_salute_pose","neck","arm salute","choreo"],["neck_wave_arm","neck","wave hello","choreo"],["neck_bow_deep","neck","deep bow","choreo"],["neck_alert_periscope","neck","periscope up","choreo"],["neck_relax_rest","neck","relax your neck","choreo"],["neck_camera_level","neck","level the camera","v14_preset"],["cmd_disco_fever","dance","do the disco","choreo"],["cmd_moonwalk","dance","do the moonwalk","choreo"],["cmd_salsa_step","dance","salsa dance","choreo"],["cmd_waltz_sway","dance","waltz","choreo"],["cmd_tango_dip","dance","tango","choreo"],["cmd_hiphop_bounce","dance","hip hop","choreo"],["cmd_robot_pop_lock","dance","do the robot","choreo"],["cmd_breakdance_freeze","dance","breakdance","choreo"],["cmd_cha_cha_slide","dance","cha cha","choreo"],["cmd_flamenco_stomp","dance","flamenco","choreo"],["cmd_samba_shake","dance","samba","choreo"],["cmd_swing_jive","dance","swing dance","choreo"],["cmd_ballet_pirouette","dance","pirouette","choreo"],["cmd_cantina_jig","dance","cantina dance","choreo"],["cmd_conga_march","dance","conga march","choreo"],["cmd_headbang_rock","dance","rock out","choreo"],["cmd_shuffle_step","dance","shuffle dance","choreo"],["cmd_boogie_shimmy","dance","boogie down","choreo"],["cmd_chill_lofi_bob","dance","chill vibes","choreo"],["cmd_synthwave_cruise","dance","synthwave","choreo"],["cmd_jazz_hands","dance","jazz hands","choreo"],["cmd_spin_twirl_dance","dance","twirl around","choreo"],["cmd_victory_lap","dance","victory lap","choreo"],["cmd_beat_dance","dance","dance party","choreo"],["cmd_play_dead","tricks","dramatic faint","choreo"],["cmd_dramatic_cape","tricks","dramatic turn","choreo"],["cmd_superhero_pose","tricks","superhero pose","choreo"],["cmd_ninja_sneak","tricks","ninja mode","choreo"],["cmd_ghost_wobble","tricks","act spooky","choreo"],["cmd_silly_sneeze","tricks","achoo","choreo"],["cmd_hiccup_hop","tricks","robot hiccup","choreo"],["cmd_facepalm","tricks","facepalm","choreo"],["cmd_mic_drop","tricks","mic drop","choreo"],["cmd_sassy_eyeroll","tricks","roll your eyes","choreo"],["cmd_hair_flip","tricks","hair flip","choreo"],["cmd_chef_kiss","tricks","chefs kiss","choreo"],["cmd_royal_bow","tricks","royal bow","choreo"],["cmd_modest_curtsy","tricks","curtsy","choreo"],["cmd_model_runway","tricks","strike a pose","choreo"],["cmd_thinking_statue","tricks","thinking pose","choreo"],["cmd_drumroll","tricks","drumroll","choreo"],["cmd_grand_finale","tricks","grand finale","choreo"],["cmd_ta_da_encore","tricks","ta da","choreo"],["cmd_glitch_reboot","tricks","glitch out","choreo"],["cmd_eureka_moment","tricks","eureka","choreo"],["cmd_belly_laugh","tricks","belly laugh","choreo"],["cmd_melodramatic_sigh","tricks","act dramatic","choreo"],["cmd_thunder_shiver","tricks","act cold","choreo"],["cmd_air_kiss","tricks","blow a kiss","choreo"],["cmd_hyper_zoomies","tricks","zoomies","choreo"],["cmd_astromech_spin","droid","r2d2 mode","choreo"],["cmd_hologram_project","droid","project a hologram","choreo"],["cmd_hyperdrive_countdown","droid","punch it chewie","choreo"],["cmd_tractor_beam_brace","droid","tractor beam","choreo"],["cmd_b2emo_lean","droid","b2emo mode","choreo"],["cmd_b2emo_shy","droid","shy droid","choreo"],["cmd_droid_chatter","droid","droid chatter","choreo"],["cmd_droid_grumble","droid","chopper mode","choreo"],["cmd_droid_warble","droid","happy droid","choreo"],["cmd_droid_sass","droid","k2so mode","choreo"],["cmd_droid_alert","droid","red alert","choreo"],["cmd_sentry_salute","droid","imperial salute","choreo"],["cmd_radar_sweep","droid","radar sweep","choreo"],["cmd_stealth_periscope","droid","stealth mode","choreo"],["cmd_power_charge","droid","power up","choreo"],["cmd_use_the_force","droid","may the force be with you","choreo"],["cmd_rebel_alliance","droid","rebel alliance","motif"],["cmd_imperial_march_hum","droid","imperial march","choreo"],["cmd_bad_motivator","droid","bad motivator","choreo"],["cmd_these_arent_the_droids","droid","these are not the droids you are looking for","choreo"],["eye_happy","eyes","show happy eyes","eye"],["eye_love","eyes","show heart eyes","eye"],["eye_curious","eyes","show curious eyes","eye"],["eye_excited","eyes","show excited eyes","eye"],["eye_sleepy","eyes","show sleepy eyes","eye"],["eye_grumpy","eyes","show grumpy eyes","eye"],["eye_surprised","eyes","show surprised eyes","eye"],["eye_confused","eyes","show confused eyes","eye"],["eye_laugh","eyes","show laughing eyes","eye"],["eye_think","eyes","show thinking eyes","eye"],["eye_listen","eyes","show listening eyes","eye"],["eye_music","eyes","show music eyes","eye"],["eye_hello","eyes","show hello eyes","eye"],["eye_bye","eyes","show goodbye eyes","eye"],["eye_yes","eyes","show yes eyes","eye"],["eye_no","eyes","show no eyes","eye"],["eye_drive","eyes","show driving eyes","eye"],["eye_stuck","eyes","show stuck eyes","eye"],["eye_battery","eyes","show battery eyes","eye"],["eye_idle","eyes","show normal eyes","eye"],["sound_happy_chirp","sounds","happy chirp","motif"],["sound_purr_trill","sounds","purr like a cat","motif"],["sound_giggle","sounds","giggle","motif"],["sound_boop","sounds","boop","motif"],["sound_laser_pew","sounds","pew pew sound","motif"],["sound_sneeze","sounds","sneeze sound","motif"],["sound_hiccup","sounds","hiccup sound","motif"],["sound_yawn","sounds","yawn sound","motif"],["sound_startle_yip","sounds","startle yip","motif"],["sound_sniff","sounds","sniff sound","motif"],["sound_grumble","sounds","grumble sound","motif"],["sound_delighted","sounds","delighted beep","motif"],["sound_cat_chirp","sounds","cat chirp","motif"],["sound_nuzzle_coo","sounds","nuzzle coo","motif"],["sound_settle_hum","sounds","cozy hum","motif"],["sound_excited_zoom","sounds","zoom sound","motif"],["sound_droid_question","sounds","question beep","motif"],["sound_droid_scan","sounds","scanner beep","motif"],["sound_curious_hmm","sounds","curious hmm","motif"],["sound_peekaboo","sounds","peekaboo chirp","motif"],["read_m18_voltage","telemetry","check m18 voltage","telemetry"],["read_roomba_battery","telemetry","check roomba battery","telemetry"],["read_charging_status","telemetry","are you charging","telemetry"],["read_front_tof","telemetry","check front tof","telemetry"],["read_rear_tof","telemetry","check rear tof","telemetry"],["read_lidar_clearance","telemetry","check lidar clearance","telemetry"],["read_imu_tilt","telemetry","check imu","telemetry"],["read_dock_distance","telemetry","how far from your dock","telemetry"],["read_map_stats","telemetry","map stats","telemetry"],["read_robot_pose","telemetry","robot pose","telemetry"],["read_tether_status","telemetry","tether status","telemetry"],["read_voice_mode","telemetry","what voice mode","telemetry"],["read_wifi_ip","telemetry","what is your ip address","telemetry"],["read_cpu_temp","telemetry","cpu temperature","telemetry"],["read_uptime","telemetry","system uptime","telemetry"],["read_disk_space","telemetry","check disk space","telemetry"],["read_memory_usage","telemetry","check memory usage","telemetry"],["read_neck_angle","telemetry","check neck angle","telemetry"],["read_room_lighting","telemetry","room brightness","telemetry"],["read_recent_sightings","telemetry","recent sightings","telemetry"],["cat_call_mochi","cats","say hi to mochi","choreo"],["cat_call_bonez","cats","say hi to bonez","choreo"],["cat_slow_blink","cats","cat slow blink","choreo"],["cat_play_bow","cats","play bow","choreo"],["cat_tail_chase","cats","chase your tail","choreo"],["cat_pounce_wiggle","cats","pounce wiggle","choreo"],["cat_gentle_watch","cats","gentle cat watch","choreo"],["cat_nuzzle","cats","nuzzle me","choreo"],["cat_treat_beg","cats","beg for treats","choreo"],["cat_tippy_taps","cats","tippy taps","choreo"],["cat_what_doing","cats","what are the cats doing","cat_vision_status"],["cat_rainy_cuddle","cats","rainy day cuddle","choreo"],["cat_stretch_shake","cats","shake it off","choreo"],["cat_butterfly_gaze","cats","butterfly gaze","choreo"],["cat_laser_dart","cats","chase the laser","choreo"],["cat_are_playing","cats","are the cats playing together","cat_vision_status"],["cat_check_bowls","cats","check the cat bowls","cat_bowl_check"],["cat_investigate_sniff","cats","sniff around","choreo"],["cat_check_meows","cats","did the cats meow","cat_info"],["cat_feeding_reminder","cats","remind me to feed the cats","droid_reminder"],["cmd_what_time","routines","what time is it","time_info"],["cmd_what_date","routines","what is today date","time_info"],["cmd_what_day","routines","what day is it","time_info"],["cmd_timer_1m","routines","set a 1 minute timer","timer"],["cmd_timer_3m","routines","set a 3 minute timer","timer"],["cmd_timer_5m","routines","set a 5 minute timer","timer"],["cmd_timer_10m","routines","set a 10 minute timer","timer"],["cmd_timer_15m","routines","set a 15 minute timer","timer"],["cmd_timer_30m","routines","set a 30 minute timer","timer"],["cmd_pomodoro_start","routines","start a pomodoro","timer"],["cmd_cancel_timers","routines","cancel all timers","droid_list"],["cmd_list_timers","routines","check my timers","droid_list"],["cmd_list_reminders","routines","check my reminders","droid_list"],["cmd_list_shopping","routines","check shopping list","droid_list"],["cmd_list_notes","routines","check my notes","droid_list"],["cmd_morning_briefing","routines","morning briefing","briefing"],["cmd_evening_winddown","routines","evening winddown","briefing"],["cmd_bedtime_mode","routines","bedtime mode","choreo"],["cmd_wake_up_stretch","routines","wake up stretch","choreo"],["cmd_water_break","routines","water break","speak"],["game_flip_coin","fun","flip a coin","fun_dyn"],["game_roll_d6","fun","roll a dice","fun_dyn"],["game_roll_d20","fun","roll a d20","fun_dyn"],["game_magic_8ball","fun","magic eight ball","fun_dyn"],["game_rps_rock","fun","rock paper scissors","fun_dyn"],["game_rps_paper","fun","i choose paper","fun_dyn"],["game_rps_scissors","fun","i choose scissors","fun_dyn"],["game_random_number","fun","pick a random number","fun_dyn"],["game_dad_joke","fun","dad joke","fun_dyn"],["game_robot_joke","fun","robot joke","fun_dyn"],["game_tell_pun","fun","tell me a pun","fun_dyn"],["game_tell_riddle","fun","tell me a riddle","fun_dyn"],["game_fun_fact","fun","fun fact","fun_dyn"],["game_space_fact","fun","space fact","fun_dyn"],["game_cat_fact","fun","cat fact","fun_dyn"],["game_robot_fact","fun","robot fact","fun_dyn"],["game_would_you_rather","fun","would you rather","fun_dyn"],["game_tongue_twister","fun","tongue twister","fun_dyn"],["game_inspirational_quote","fun","inspirational quote","fun_dyn"],["game_compliment_me","fun","compliment me","fun_dyn"],["ws_status","workshop","workshop status","workshop"],["ws_build_diagnostic","workshop","build a diagnostic tool","workshop"],["ws_build_house_tool","workshop","build a house tool","workshop"],["ws_build_3d_print","workshop","design a 3d print","workshop"],["ws_ask_to_play_game","workshop","ask to play a game","workshop"],["ws_make_cat_game","workshop","lets make a cat game","workshop"],["ws_make_rhythm_game","workshop","lets make a rhythm game","workshop"],["ws_make_radar_game","workshop","lets make a radar game","workshop"],["ws_make_dock_game","workshop","lets make a docking game","workshop"],["ws_play_solo_game","workshop","play our game","workshop"],["ws_clear_bench","workshop","clear the workbench","workshop"],["ws_list_ideas","workshop","what are your workshop ideas","workshop"],["ws_list_projects","workshop","what have you built","workshop"],["ws_bored_check","workshop","are you bored","workshop"],["ws_upgrade_latest","workshop","upgrade latest tool","workshop"],["social_good_morning","social","good morning","choreo"],["social_good_afternoon","social","good afternoon","speak"],["social_good_evening","social","good evening","speak"],["social_good_night","social","good night","choreo"],["social_how_are_you","social","how are you doing","speak"],["social_good_boy","social","good boy","choreo"],["social_love_you","social","love you buddy","choreo"],["social_miss_you","social","i missed you","choreo"],["social_high_five","social","high five","choreo"],["social_fist_bump","social","fist bump","choreo"],["social_hug_me","social","give me a hug","choreo"],["social_cheer_me_up","social","cheer me up","choreo"],["social_im_stressed","social","i am stressed","choreo"],["social_im_bored","social","i am bored","choreo"],["social_im_tired","social","i am tired","choreo"],["social_celebrate","social","lets celebrate","choreo"],["social_who_made_you","social","who made you","speak"],["social_what_is_your_name","social","what is your name","speak"],["social_are_you_happy","social","are you happy","choreo"],["social_say_cheese","social","say cheese","choreo"],["well_box_breathing","wellness","box breathing","choreo"],["well_deep_breath","wellness","deep breath","speak"],["well_zen_meditate","wellness","zen mode","choreo"],["well_posture_check","wellness","posture check","speak"],["well_eye_break_20_20","wellness","eye break","speak"],["well_stretch_reminder","wellness","stretch break","choreo"],["well_focus_mode","wellness","focus mode","speak"],["well_study_buddy","wellness","study buddy","speak"],["well_gratitude_prompt","wellness","gratitude prompt","speak"],["well_daily_affirmation","wellness","daily affirmation","speak"],["well_calm_down","wellness","calm me down","choreo"],["well_power_nap","wellness","power nap timer","timer"],["well_desk_ergonomics","wellness","ergonomics check","speak"],["well_hydration_check","wellness","drink water check","speak"],["well_mood_check","wellness","mood check","affect_info"],["house_list_places","house","what rooms do you know","places_info"],["house_list_commands","house","what commands do you know","help"],["house_command_count","house","how many commands do you know","help"],["house_list_dances","house","what dances do you know","help"],["house_list_tricks","house","what tricks do you know","help"],["house_list_sounds","house","what sounds can you make","help"],["house_list_eyes","house","what eye expressions","help"],["house_homelab_status","house","homelab status","droid_homelab"],["house_weather_check","house","what is the weather","droid_weather"],["house_check_cats_summary","house","cat report","cat_info"],["house_check_owner","house","who is your owner","owner_info"],["house_curiosity_on","house","turn curiosity on","curiosity"],["house_curiosity_off","house","turn curiosity off","curiosity"],["house_quiet_check","house","are you muted","speak"],["house_affect_mood","house","check your mood","affect_info"],["house_recent_dreams","house","what did you dream","dream_info"],["house_memory_count","house","how many memories do you have","memory_count"],["house_whisper_reply","house","speak softly","speak"],["house_loud_reply","house","speak up","speak"],["house_show_off","house","show off","choreo"]];

  const CAT_LABELS = {
    all: '✨ All (300)',
    motion: '🛞 Motion',
    neck: '🦾 Neck',
    dance: '💃 Dances',
    tricks: '🎭 Tricks',
    droid: '🤖 Droid',
    eyes: '👀 Eyes',
    sounds: '🔊 Sounds',
    telemetry: '📡 Sensors',
    cats: '🐾 Cats',
    routines: '⏱️ Timers & Routines',
    fun: '🎲 Fun & Trivia',
    workshop: '🔨 Workshop',
    social: '💛 Social',
    wellness: '🧘 Wellness',
    house: '🏠 House',
  };

  let activeCat = 'all';
  let query = '';
  let lastConnected = null;

  const countBadge = el('span', { className: 'status-chip playable', text: '300 Ready' });
  const replyBanner = el('div', {
    className: 'changelog-box',
    style: 'margin-bottom:8px;border-color:#38bdf8;color:#e0f2fe;',
    text: '🎤 Tap any of Toto’s 300 voice commands below (or say "Toto <phrase>" out loud) to run it immediately.',
  });
  const searchInput = el('input', {
    type: 'search',
    placeholder: 'Search 300 voice commands (e.g. 360, disco, tof, timer, workshop)…',
    style: 'width:100%;background:#091520;color:#eaf4f8;border:1px solid #234056;border-radius:9px;padding:8px 10px;margin-bottom:8px;',
  });
  const filterRow = el('div', { className: 'btn-group', style: 'margin-bottom:8px;' });
  const cmdGrid = el('div', { className: 'btn-group' });

  const card = el('section', { className: 'card', style: 'margin-top:12px;' },
    el('div', { className: 'card-head' }, el('h2', { text: '🎤 300 Voice Commands Studio' }), countBadge),
    el('div', { className: 'card-body' },
      replyBanner,
      searchInput,
      filterRow,
      cmdGrid
    )
  );
  mount.append(card);

  function triggerCommand([id, cat, example]) {
    if (!window.TotoUI.isConnected()) {
      setToast('Connect to Toto first.');
      return;
    }
    replyBanner.textContent = `🎤 Sent: "Toto, ${example}"…`;
    setToast(`Voice command: "${example}"`);
    sendRobotAction({ action: 'voice_command', text: `Toto ${example}`, cmd_id: id, category: cat });
  }

  function renderFilters() {
    filterRow.replaceChildren(...Object.entries(CAT_LABELS).map(([key, label]) => {
      const b = el('button', {
        type: 'button',
        className: activeCat === key ? 'active' : '',
        style: 'min-height:30px;padding:4px 9px;font-size:11px;',
        text: label,
      });
      b.addEventListener('click', () => {
        activeCat = key;
        renderFilters();
        renderCommands();
      });
      return b;
    }));
  }

  function renderCommands() {
    const connected = window.TotoUI.isConnected();
    const q = query.trim().toLowerCase();
    const filtered = COMMANDS.filter(([id, cat, ex]) => {
      if (activeCat !== 'all' && cat !== activeCat) return false;
      if (!q) return true;
      return ex.toLowerCase().includes(q) || id.toLowerCase().includes(q) || cat.toLowerCase().includes(q);
    });
    countBadge.textContent = `${filtered.length} / 300`;
    const shown = q || activeCat !== 'all' ? filtered : filtered.slice(0, 60);
    cmdGrid.replaceChildren(...shown.map(item => {
      const [id, cat, example, kind] = item;
      const b = el('button', {
        type: 'button',
        'data-vcmd': id,
        disabled: !connected,
        className: (kind === 'nav' || kind === 'choreo') ? 'primary' : (cat === 'workshop' || cat === 'telemetry' ? 'info' : ''),
        style: 'min-height:33px;padding:5px 9px;font-size:11.5px;',
        text: `🗣️ "${example}"`,
      });
      b.addEventListener('click', () => triggerCommand(item));
      return b;
    }));
    if (!q && activeCat === 'all' && filtered.length > shown.length) {
      const moreBtn = el('button', {
        type: 'button',
        className: 'info',
        style: 'min-height:33px;padding:5px 11px;font-size:11.5px;',
        text: `🔎 Search or pick a category above to view all ${filtered.length} commands`,
      });
      moreBtn.addEventListener('click', () => searchInput.focus());
      cmdGrid.appendChild(moreBtn);
    }
  }

  searchInput.addEventListener('input', () => {
    query = searchInput.value || '';
    renderCommands();
  });

  const prevActionReply = window.__onTotoActionReply;
  window.__onTotoActionReply = res => {
    if (typeof prevActionReply === 'function') prevActionReply(res);
    if (res && res.action === 'voice_command' && res.reply) {
      replyBanner.textContent = `🤖 Toto: ${res.reply}`;
      setToast(res.reply);
    }
  };

  const prevLive = window.__onTotoLiveUpdate;
  window.__onTotoLiveUpdate = bundle => {
    if (typeof prevLive === 'function') prevLive(bundle);
    const conn = bundle?.connected === true;
    if (conn !== lastConnected) {
      lastConnected = conn;
      cmdGrid.querySelectorAll('button[data-vcmd]').forEach(b => { b.disabled = !conn; });
    }
  };

  renderFilters();
  renderCommands();
})();
