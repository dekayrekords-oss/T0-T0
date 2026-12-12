(() => {
  'use strict';
  const mount = document.getElementById('moves-studio-mount');
  if (!mount || !window.TotoUI) return;
  const { el, sendRobotAction, setToast } = window.TotoUI;

  const DEFAULT_MOVES = [
    // Original 30 Studio Moves
    ['disco_fever', 'dance', 'euphoric', 'dance', false],
    ['robot_pop_lock', 'dance', 'hyperfocus', 'dance', false],
    ['waltz_sway', 'dance', 'enchanted', 'vibing', false],
    ['salsa_step', 'dance', 'excitement', 'dance', false],
    ['headbang_rock', 'dance', 'zoomies', 'dance', false],
    ['moonwalk_glide', 'dance', 'smug', 'dance', false],
    ['boogie_shimmy', 'dance', 'sugar_rush', 'dance', false],
    ['tango_dip', 'dance', 'dramatic', 'dance', false],
    ['hiphop_bounce', 'dance', 'cheeky', 'vibing', false],
    ['spin_twirl_dance', 'dance', 'victorious', 'spin_out', false],
    ['chill_lofi_bob', 'dance', 'cozy', 'vibing', false],
    ['cantina_jig', 'dance', 'goofy', 'dance', false],
    ['victory_lap_spin', 'trick', 'triumphant', 'supernova', false],
    ['royal_bow', 'trick', 'grateful', 'nuzzle', false],
    ['ninja_sneak', 'trick', 'scheming', 'stalk_leap', false],
    ['silly_sneeze', 'trick', 'flustered', 'sneeze', false],
    ['hiccup_hop', 'trick', 'silly_bounce', 'hiccup', false],
    ['laser_chase_dart', 'trick', 'pounce', 'laser', false],
    ['butterfly_gaze', 'trick', 'whimsical', 'butterfly', false],
    ['air_kiss_flutter', 'trick', 'adoration', 'air_kiss', false],
    ['thunder_shiver', 'trick', 'scared', 'thunder', false],
    ['superhero_pose', 'trick', 'proud', 'supernova', false],
    ['bored_fidget', 'bored', 'bored', 'bored_sigh', false],
    ['stretch_and_shake', 'bored', 'wakeup', 'headshake', false],
    ['peek_around_corner', 'bored', 'curious_tilt', 'look_around', false],
    ['sassy_eyeroll', 'bored', 'eyeroll', '', false],
    ['hyper_zoomie_wiggle', 'bored', 'zoomies', 'bubbles', false],
    ['zen_meditate', 'bored', 'zen', 'lullaby', false],
    ['starstruck_awe', 'bored', 'starstruck', 'firefly', false],
    ['ta_da_encore', 'bored', 'euphoric', 'supernova', false],
    // 50 New Physical Animations & Poses Tied with iPhone Living Face Animations
    ['breakdance_freeze', 'dance', 'victorious', 'spin_out', true],
    ['ballet_pirouette', 'dance', 'enchanted', 'spin_out', true],
    ['cha_cha_slide', 'dance', 'excitement', 'dance', true],
    ['swing_jive', 'dance', 'euphoric', 'dance', true],
    ['flamenco_stomp', 'dance', 'dramatic', 'dance', true],
    ['shuffle_step', 'dance', 'sugar_rush', 'dance', true],
    ['samba_shake', 'dance', 'goofy', 'bubbles', true],
    ['synthwave_cruise', 'dance', 'astral', 'vibing', true],
    ['conga_march', 'dance', 'happy', 'dance', true],
    ['jazz_hands_sway', 'dance', 'cheeky', 'supernova', true],
    ['thinking_statue', 'pose', 'calculating', 'look_around', true],
    ['stargazer_pose', 'pose', 'stardust', 'firefly', true],
    ['sentry_salute', 'pose', 'proud', 'supernova', true],
    ['dramatic_cape_turn', 'pose', 'dramatic', 'turn_right', true],
    ['modest_curtsy', 'pose', 'bashful', 'nuzzle', true],
    ['model_runway_pose', 'pose', 'smug', 'air_kiss', true],
    ['power_charge_stance', 'pose', 'reassured', 'charging', true],
    ['detective_peer', 'pose', 'suspicious', 'look_around', true],
    ['melodramatic_sigh', 'pose', 'wistful', 'rainy_gaze', true],
    ['sunbeam_bask', 'pose', 'blissful', 'lullaby', true],
    ['b2emo_loyal_lean', 'droid', 'devoted', 'come', true],
    ['b2emo_shy_huddle', 'droid', 'timid', 'bump', true],
    ['hyperdrive_countdown', 'droid', 'excitement', 'supernova', true],
    ['radar_sweep_360', 'droid', 'hyperfocus', 'look_around', true],
    ['hologram_project', 'droid', 'telepathic', 'firefly', true],
    ['tractor_beam_brace', 'droid', 'protective', 'bump', true],
    ['glitch_reboot_shake', 'droid', 'confused', 'headshake', true],
    ['stealth_periscope', 'droid', 'scheming', 'peekaboo', true],
    ['astromech_alert_spin', 'droid', 'shocked', 'turn_left', true],
    ['charging_dock_stretch', 'droid', 'cozy', 'charging', true],
    ['kitty_slow_blink_bow', 'companion', 'cherished', 'cat', true],
    ['pounce_wiggle_ready', 'companion', 'pounce', 'stalk_leap', true],
    ['treat_beg_perk', 'companion', 'hopeful', 'come', true],
    ['tail_chase_circle', 'companion', 'goofy', 'spin_out', true],
    ['nose_boop_recoil', 'companion', 'giggle', 'peekaboo', true],
    ['belly_laugh_rock', 'companion', 'giggle', 'bubbles', true],
    ['sleepy_head_bob', 'companion', 'catnap', 'big_yawn', true],
    ['hide_and_peek_left', 'companion', 'coy', 'turn_left', true],
    ['hide_and_peek_right', 'companion', 'coy', 'turn_right', true],
    ['rainy_day_cuddle', 'companion', 'comforted', 'rainy_gaze', true],
    ['double_take_shock', 'trick', 'shocked', 'headshake', true],
    ['chef_kiss_salute', 'trick', 'adoration', 'air_kiss', true],
    ['mic_drop_nod', 'trick', 'triumphant', 'supernova', true],
    ['facepalm_droop', 'trick', 'embarrassed', 'bored_sigh', true],
    ['eureka_lightbulb', 'trick', 'eureka', 'firefly', true],
    ['drumroll_shimmy', 'trick', 'inspired', 'vibing', true],
    ['spooky_ghost_wobble', 'trick', 'phantom', 'thunder', true],
    ['happy_applause_bob', 'trick', 'grateful', 'bubbles', true],
    ['sassy_hair_flip', 'trick', 'salty', 'turn_left', true],
    ['grand_finale_bow', 'pose', 'victorious', 'supernova', true],
  ].map(([id, category, iphone_mood, iphone_action, is_new_50]) => ({
    id,
    label: id.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase()),
    category,
    mood: iphone_mood,
    iphone_mood,
    iphone_action,
    is_new_50,
  }));

  let catalog = DEFAULT_MOVES;
  let filter = 'all';
  let loadedRemote = false;
  let lastConnectedState = null;

  const musicBadge = el('span', { id: 'moves-music-badge', text: 'Listening…' });
  const iphonePreview = el('div', {
    id: 'moves-iphone-preview',
    className: 'changelog-box',
    style: 'margin-bottom:8px;border-color:#38bdf8;color:#e0f2fe;',
    text: '📱 iPhone Living Face Sync: Tap any animation or pose to drive Toto’s V14 neck, base & iPhone OLED face animation together.',
  });
  const danceNowBtn = el('button', { type: 'button', className: 'primary', text: '💃 Auto-Dance to Music' });
  danceNowBtn.addEventListener('click', () => {
    sendRobotAction({ action: 'choreo_move', move: 'random_dance' });
    setToast('Asking Toto to dance!');
  });
  const randomPoseBtn = el('button', { type: 'button', className: 'info', text: '🎲 Random New Pose' });
  randomPoseBtn.addEventListener('click', () => {
    const newList = catalog.filter(m => m.is_new_50);
    const pick = newList.length ? newList[Math.floor(Math.random() * newList.length)] : catalog[0];
    if (pick) triggerMove(pick);
  });

  const filterBar = el('div', { className: 'btn-group', style: 'margin-bottom:8px;' });
  const grid = el('div', { className: 'btn-group', id: 'moves-grid' });

  const card = el('section', { className: 'card' },
    el('div', { className: 'card-head' }, el('h2', { text: '🕺 80 Physical Animations & iPhone Poses' }), musicBadge),
    el('div', { className: 'card-body' },
      el('p', { style: 'margin:0 0 8px;font-size:12px;color:#b8cfdd;', text: 'Synchronized physical moves (V14 neck + ToF-safe wheels + audio) paired directly with iPhone Living Face v3 OLED animations.' }),
      el('div', { className: 'btn-group' }, danceNowBtn, randomPoseBtn),
      iphonePreview,
      filterBar,
      grid
    )
  );
  mount.append(card);

  function triggerMove(m) {
    sendRobotAction({ action: 'choreo_move', move: m.id });
    const moodTxt = m.iphone_mood || m.mood || 'happy';
    const animTxt = m.iphone_action || 'expressive';
    iphonePreview.textContent = `📱 iPhone Animation Synced — ${m.label}: mood="${moodTxt}" · action="${animTxt}"${m.reason ? ' · ' + m.reason : ''}`;
    setToast(`Sending animation: ${m.label} (📱 ${moodTxt}/${animTxt})`);
  }

  function renderFilters() {
    const counts = {
      all: catalog.length,
      new50: catalog.filter(m => m.is_new_50).length,
      dance: catalog.filter(m => m.category === 'dance').length,
      pose: catalog.filter(m => m.category === 'pose').length,
      droid: catalog.filter(m => m.category === 'droid').length,
      companion: catalog.filter(m => m.category === 'companion').length,
      trick: catalog.filter(m => m.category === 'trick' || m.category === 'bored').length,
    };
    filterBar.replaceChildren(...[
      ['all', `All (${counts.all})`],
      ['new50', `✨ New (${counts.new50})`],
      ['dance', `🎵 Dances (${counts.dance})`],
      ['pose', `🗿 Poses (${counts.pose})`],
      ['droid', `🤖 Droid (${counts.droid})`],
      ['companion', `🐾 Pet/Cat (${counts.companion})`],
      ['trick', `🎭 Tricks (${counts.trick})`],
    ].map(([key, txt]) => {
      const b = el('button', { type: 'button', className: filter === key ? 'active' : '', text: txt, style: 'min-height:32px;padding:4px 10px;font-size:11.5px;' });
      b.addEventListener('click', () => { filter = key; renderFilters(); renderGrid(); });
      return b;
    }));
  }

  function catIcon(cat) {
    if (cat === 'dance') return '🎵 ';
    if (cat === 'pose') return '🗿 ';
    if (cat === 'droid') return '🤖 ';
    if (cat === 'companion') return '🐾 ';
    if (cat === 'bored') return '😴 ';
    return '✨ ';
  }

  function renderGrid() {
    const connected = window.TotoUI.isConnected();
    const list = filter === 'all'
      ? catalog
      : (filter === 'new50'
        ? catalog.filter(m => m.is_new_50)
        : (filter === 'trick'
          ? catalog.filter(m => m.category === 'trick' || m.category === 'bored')
          : catalog.filter(m => m.category === filter)));
    grid.replaceChildren(...list.map(m => {
      const animTag = m.iphone_action ? ` · 📱${m.iphone_action}` : '';
      const b = el('button', {
        type: 'button',
        'data-move': m.id,
        disabled: !connected,
        className: (m.category === 'dance' || m.category === 'pose') ? 'info' : (m.category === 'companion' ? 'primary' : ''),
        style: 'min-height:34px;padding:5px 9px;font-size:11.5px;',
        text: `${catIcon(m.category)}${m.label}${animTag}`,
      });
      b.addEventListener('click', () => triggerMove(m));
      return b;
    }));
  }

  window.__onTotoMovesCatalog = data => {
    if (data && Array.isArray(data.items) && data.items.length) {
      catalog = data.items;
      loadedRemote = true;
      renderFilters();
      renderGrid();
    }
  };

  const priorUpdate = window.__onTotoLiveUpdate;
  window.__onTotoLiveUpdate = bundle => {
    if (typeof priorUpdate === 'function') priorUpdate(bundle);
    const connected = bundle?.connected === true;
    danceNowBtn.disabled = !connected;
    randomPoseBtn.disabled = !connected;
    const music = bundle?.brain?.music || bundle?.brain?.mind?.music || {};
    if (!connected) {
      musicBadge.textContent = 'Offline';
    } else if (music.music_playing) {
      musicBadge.textContent = `🎵 Playing${music.bpm ? ' · ' + Math.round(music.bpm) + ' BPM' : ''}${music.last_dance ? ' · ' + String(music.last_dance).replace(/_/g, ' ') : ''}`;
    } else {
      musicBadge.textContent = `${catalog.length} Moves · Ready`;
    }
    if (connected !== lastConnectedState) {
      lastConnectedState = connected;
      grid.querySelectorAll('button[data-move]').forEach(btn => { btn.disabled = !connected; });
    }
    if (connected && !loadedRemote) {
      loadedRemote = true;
      window.TotoAndroid?.fetchMovesCatalog?.();
    }
  };

  renderFilters();
  renderGrid();
})();
