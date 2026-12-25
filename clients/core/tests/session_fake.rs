//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::{Duration, Instant};

use freefall_client_core::backend::{AxAction, Input};
use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::media;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{self, AxNode, CaptureScope, TargetBinding, WindowInfo};
use freefall_client_core::protocol::*;
use freefall_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, ts, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "ts": ts, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        loop {
            let (k, d) = self.next();
            // Echo: the client reports client.state after each batch in
            // Private mode; the brain takes it in any order, so a test
            // waiting for another event passes over it.
            if k == "client.state" && kind != "client.state" {
                continue;
            }
            assert_eq!(k, kind, "{d}");
            return d;
        }
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    session_with(mode, private, |_| {})
}

fn session_with(
    mode: Mode,
    private: bool,
    tweak: impl FnOnce(&mut ClientConfig),
) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    tweak(&mut cfg);
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn password_manager_windows_are_hidden_from_every_frame_unless_turned_off() {
    // A 1Password-like window over the FixtureApp window, and one off the display.
    let vault = [200.0, 150.0, 300.0, 200.0];
    for private in [false, true] {
        let (mut c, mut brain, h) = session(Mode::DryRun, private);
        h.password_managers
            .borrow_mut()
            .extend([vault, [5000.0, 0.0, 10.0, 10.0]]);
        assert!(c.capture_once().unwrap());
        brain.expect("media");
        assert_eq!(h.plans.borrow().last().unwrap().hide, vec![vault], "private={private}");
    }
    let (mut c, mut brain, h) = session_with(Mode::DryRun, false, |cfg| cfg.hide_password_managers = false);
    h.password_managers.borrow_mut().push(vault);
    h.opens_during_grab.borrow_mut().push([0.0, 0.0, 50.0, 50.0]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert!(h.plans.borrow().last().unwrap().hide.is_empty());
    assert!(
        h.hidden.borrow().last().unwrap().is_empty(),
        "turned off: nothing read after the grab either"
    );
}

#[test]
fn names_inside_a_password_manager_window_stay_here_like_its_picture() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    h.password_managers.borrow_mut().push([200.0, 150.0, 300.0, 200.0]);
    *h.tree.borrow_mut() = vec![AxNode {
        children: vec![
            button("My bank login", [250, 200, 80, 20], true),
            button("Save", [800, 600, 80, 20], true),
        ],
        ..button("page", [0, 0, 1000, 800], true)
    }];
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let told = brain.expect("ax.elements").to_string();
    assert!(told.contains("Save") && !told.contains("My bank login"), "{told}");
}

#[test]
fn a_password_manager_that_opens_during_the_grab_is_hidden_too() {
    // The list is read before the grab and again after it: a window that
    // came up in between is blacked out in this frame, not the next one.
    let (vault, prompt) = ([200.0, 150.0, 300.0, 200.0], [600.0, 100.0, 200.0, 120.0]);
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    h.password_managers.borrow_mut().push(vault);
    h.opens_during_grab.borrow_mut().push(prompt);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(h.plans.borrow().last().unwrap().hide, vec![vault]);
    assert_eq!(*h.hidden.borrow().last().unwrap(), vec![vault, vault, prompt]);
}

#[test]
fn crop_refusal_and_stale_live_window_do_not_send_input() {
    let (mut client, mut brain, _) = session(Mode::DryRun, false);
    assert!(client.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    for seq in [0, 1] {
        brain.say("capture.crop", json!({"query_id":"part","seq":seq,"rect":[0,0,20,20]}));
        client.pump(T).unwrap();
        assert_eq!(
            brain.expect("capture.crop.result"),
            json!({"query_id":"part","seq":seq})
        );
    }
    let result = command(
        &mut brain,
        &mut client,
        json!([{"cmd_id":"click","line":"click 5 5","frame_seq":1,"window":"moved"}]),
    );
    assert_eq!(result[0]["error"], "stale_target");
}

/// Echo: the words in the picture (capture.crop with text), asked for the newest frame.
fn words_read(c: &mut Client<MemTransport>, brain: &mut Brain) -> Value {
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let seq = brain.expect("media.frame.meta")["seq"].clone();
    brain.expect("ax.elements"); // one look before
    brain.say("capture.crop", json!({"query_id": "w", "seq": seq, "rect": [0, 0, 1280, 800], "text": true}));
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    let answer = brain.expect("capture.crop.result");
    assert_eq!(answer["query_id"], "w");
    answer["lines"].clone()
}

fn seen(word: &str, x: f64, y: f64) -> SeenWord {
    SeenWord(word.into(), x, y, 60.0, 14.0)
}

#[test]
fn words_in_the_picture_are_told_without_password_fields() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    *h.words.borrow_mut() = Some(vec![
        vec![seen("Render", 120.0, 120.0), seen("hunter2", 210.0, 302.0)],
    ]);
    let password = AxNode { secure: true, ..button("Password", [200, 300, 200, 20], true) };
    *h.tree.borrow_mut() = vec![AxNode { children: vec![password], ..button("page", [100, 100, 800, 500], true) }];
    let lines = words_read(&mut c, &mut brain);
    assert_eq!(lines, json!([[["Render", 120.0, 120.0, 60.0, 14.0]]]));
}

#[test]
fn a_password_field_that_went_away_or_came_meanwhile_still_hides_its_words() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    *h.words.borrow_mut() = Some(vec![vec![seen("hunter2", 210.0, 302.0)]]);
    *h.tree.borrow_mut() = vec![AxNode { secure: true, ..button("", [200, 300, 200, 20], true) }];
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let seq = brain.expect("media.frame.meta")["seq"].clone();
    brain.expect("ax.elements"); // one look before
    h.tree.borrow_mut().clear(); // gone from the tree, still in the picture
    brain.say("capture.crop", json!({"query_id": "w", "seq": seq, "rect": [0, 0, 1280, 800], "text": true}));
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    assert_eq!(brain.expect("capture.crop.result")["lines"], json!([]));
}

#[test]
fn no_words_when_nobody_knows_where_the_password_fields_are() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    *h.words.borrow_mut() = Some(vec![vec![seen("Render", 120.0, 120.0)]]);
    // a tree that is cut off
    *h.tree.borrow_mut() = vec![button("row", [0, 0, 5, 5], true); 3000];
    assert_eq!(words_read(&mut c, &mut brain), Value::Null);
    // known again: the next look tells them
    h.tree.borrow_mut().truncate(10);
    assert_eq!(words_read(&mut c, &mut brain)[0][0][0], "Render");
    // an older picture is not read
    brain.say("capture.crop", json!({"query_id": "w", "seq": 0, "rect": [0, 0, 1280, 800], "text": true}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("capture.crop.result").get("lines"), None);
}

#[test]
fn a_window_of_another_program_on_top_keeps_its_words() {
    let other = TargetBinding { pid: 7, start_time: 7 };
    let win = |owner, rect| WindowInfo { owner, rect, on_screen: true };
    let windows = [win(other, [100.0, 100.0, 200.0, 200.0]), win(APP, [0.0, 0.0, 1000.0, 1000.0])];
    let lines = vec![vec![seen("chat", 120.0, 120.0), seen("mine", 500.0, 120.0)]];
    let told = privacy::words_told(lines.clone(), &[], &windows, APP, [0.0, 0.0, 1000.0, 1000.0], [1000, 1000]);
    assert_eq!(told, vec![vec![seen("mine", 500.0, 120.0)]]);
    // the frame is half the size of the screen: windows are in screen points
    let told = privacy::words_told(lines, &[], &windows, APP, [0.0, 0.0, 2000.0, 2000.0], [1000, 1000]);
    assert_eq!(told, vec![vec![seen("chat", 120.0, 120.0)]]);
}

#[test]
fn frames_say_they_were_captured_after_the_inputs_before_them() {
    // The brain's settle counts a frame captured after a command's `at` as
    // showing that command, even when the frame beats the acknowledgement.
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let first = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"}]),
    );
    let at = r[0]["at"].as_f64().unwrap();
    assert!(first <= at);
    std::thread::sleep(Duration::from_millis(2));
    assert!(c.capture_once().unwrap());
    let ts = brain.expect("media")["ts"].as_f64().unwrap();
    let captured = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    assert!(at < captured && captured <= ts, "{at} < {captured} <= {ts}");
}

#[test]
fn commands_inherit_the_batch_frame_unless_they_name_their_own() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], 1);
    brain.expect(ev::FRAME_META);
    let mut send = |batch| {
        brain.say(ev::COMMANDS, batch);
        c.pump(T).unwrap();
        brain.expect(ev::COMMAND_RESULTS)["results"].take()
    };

    let results = send(json!({"frame_seq": 1, "cmds": [
        {"cmd_id": "batch", "line": "click 10 20"},
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 99},
        {"cmd_id": "own", "line": "click 10 20", "frame_seq": 0, "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true, "{results}");
    assert_eq!(results[0]["observed"]["planned"][0], "mouse_move 10.5 20.5");
    assert_eq!(results[1]["ok"], true);
    assert_eq!(results[2]["error"], "no_frame_mapping");

    let results = send(json!({"frame_seq": 99, "cmds": [
        {"cmd_id": "override", "line": "click 10 20", "frame_seq": 1},
        {"cmd_id": "unavailable", "line": "click 10 20", "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");

    let results = send(json!({"cmds": [
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 1},
        {"cmd_id": "missing", "line": "click 10 20"}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "sleep 40", "mouse_down left", "sleep 80", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn background_refuses_focus_stealing_element_lines_and_says_why() {
    // #747: in Background mode a focus line, or a press on a text field (which
    // focuses it), would pull the target to the front. The client refuses it
    // before the backend is called, and the refusal goes back to the brain as
    // a failed result with a reason, never dropped.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let field = AxNode {
        role: "field".into(),
        title: Some("Name".into()),
        enabled: true,
        owner: Some(APP),
        rect: [300, 400, 200, 30],
        ..Default::default()
    };
    h.tree
        .borrow_mut()
        .extend([button("Search", [600, 300, 80, 30], true), field]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["role"], json!("field"));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "focus #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "press #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c3", "line": "focus #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c5", "line": "type #2 \"Ada\"", "frame_seq": 1, "mode": "background", "element": el(2)},
        ]),
    );
    assert_eq!(r.len(), 5, "every line gets a result: {r:?}");
    for (i, id) in ["c1", "c2", "c3"].iter().enumerate() {
        assert_eq!(r[i]["cmd_id"], json!(id));
        assert_eq!(r[i]["ok"], json!(false), "{id} is refused: {}", r[i]);
        let why = r[i]["error"].as_str().expect("a refusal carries its reason");
        assert!(why.starts_with("background_focus: "), "{why}");
        assert!(why.contains("Drive mode"), "the reason says what to do instead: {why}");
    }
    // Pressing a button and typing into a field still run in Background.
    assert_eq!(r[3]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[4]["observed"]["via"], json!("ax-insert"));
    let acted = h.acted.borrow();
    assert_eq!(acted.len(), 2, "the refused lines never reached the backend: {acted:?}");
    assert!(acted.iter().all(|(_, a)| *a != AxAction::Focus));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn guide_mode_refuses_every_acting_command_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    // A brain (buggy or compromised) sending acting lines in guide: every one refused here.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c2", "line": "press return", "frame_seq": 1},
            {"cmd_id": "c3", "line": "type \"hi\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c5", "line": "focus #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c6", "line": "scroll 10 10 0 3", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c7", "line": "say \"It is the blue button\"", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    for res in &r[..6] {
        assert_eq!(res["ok"], json!(false), "{res}");
        assert_eq!(res["error"], json!("bad_command: guide mode never acts"), "{res}");
    }
    assert_eq!(r[6]["observed"]["via"], json!("noop"), "say is not input");
    assert!(h.posted.borrow().is_empty(), "nothing posted in guide");
    assert!(h.acted.borrow().is_empty(), "no accessibility action in guide");
}

/// Issue #4: Calculator opened on the second monitor, and the frames went on showing the first.
#[test]
fn the_frames_show_the_monitor_the_window_in_front_is_on() {
    use freefall_client_core::backend::{Capture, Frame};
    use freefall_client_core::privacy::{CapturePlan, WindowInfo};
    use std::{cell::{Cell, RefCell}, rc::Rc};

    struct Screens {
        inner: fakes::FakeCapture,
        front: Rc<Cell<Option<[f64; 4]>>>,
        ids: Rc<RefCell<Vec<u32>>>,
    }

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            let origins = [[0.0, 0.0], [1280.0, 0.0], [-1280.0, -200.0]];
            let screen = |id: &u32| DisplayInfo { id: *id, origin: origins[*id as usize - 1], ..self.inner.display.clone() };
            self.ids.borrow().iter().map(screen).collect()
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            let d = self.displays().into_iter().find(|d| d.id == display)?;
            Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
        }
        fn front_rect(&self) -> Option<[f64; 4]> {
            self.front.get()
        }
        fn windows(&self) -> Vec<WindowInfo> {
            Vec::new()
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.inner.grab(display, plan)
        }
    }

    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, _h) = fakes::backends(None);
    let (front, ids) = (Rc::new(Cell::new(None)), Rc::new(RefCell::new(vec![1, 2, 3])));
    backends.capture = Box::new(Screens { inner: Default::default(), front: front.clone(), ids: ids.clone() });
    let mut c = Client::new(ClientConfig::new("freefall-windows/0.1"), client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    let mut shown = |rect: Option<[f64; 4]>, there: &[u32]| {
        front.set(rect);
        *ids.borrow_mut() = there.to_vec();
        assert!(c.capture_once().unwrap());
        brain.expect("media");
        brain.expect("media.frame.meta")["display"].clone()
    };
    let all = [1, 2, 3];
    assert_eq!(shown(None, &all), 1);
    assert_eq!(shown(Some([1500.0, 100.0, 320.0, 500.0]), &all), 2);
    assert_eq!(shown(None, &all), 2, "the desktop or the taskbar in front: it stays");
    assert_eq!(shown(Some([-600.0, 0.0, 800.0, 500.0]), &all), 3, "where most of the window is");
    assert_eq!(shown(Some([9000.0, 9000.0, 10.0, 10.0]), &all), 3, "on no monitor: it stays");
    assert_eq!(shown(None, &[1]), 1, "unplugged: back to the first");
    assert_eq!(shown(Some([100.0, 100.0, 500.0, 500.0]), &all), 1);

    // A click lands on that monitor.
    assert_eq!(shown(Some([1500.0, 100.0, 320.0, 500.0]), &all), 2);
    let r = command(&mut brain, &mut c, json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 8, "mode": "dry-run"}]));
    assert_eq!(r[0]["observed"]["planned"][0], "mouse_move 1290.5 10.5");
}

#[test]
fn windows_private_session_announces_the_selected_display_before_the_first_frame() {
    use freefall_client_core::backend::{Capture, Frame};
    use freefall_client_core::privacy::{CapturePlan, WindowInfo};

    struct Screens(fakes::FakeCapture);

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            let screen = |id, origin| DisplayInfo {
                id,
                origin,
                ..self.0.display.clone()
            };
            vec![
                screen(1, [0.0, 0.0]),
                screen(3, [1280.0, 0.0]),
                screen(7, [-1280.0, -200.0]),
            ]
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            let d = self.displays().into_iter().find(|d| d.id == display)?;
            Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            vec![WindowInfo {
                owner: APP,
                rect: [-1280.0, -200.0, 1280.0, 800.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.0.grab(display, plan)
        }
    }

    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Screens(fakes::FakeCapture {
        owner: Some(APP),
        ..Default::default()
    }));
    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 7,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    let create: SessionCreate = serde_json::from_value(brain.expect("session.create")).unwrap();
    assert_eq!(create.displays.iter().map(|d| d.id).collect::<Vec<_>>(), [7, 1, 3]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["display"], 7);
    assert_eq!(meta["region"], json!([-1280.0, -200.0, 1280.0, 800.0]));
    brain.expect("ax.elements");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "p", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["observed"]["planned"][0], "mouse_move -1269.5 -189.5");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn each_capture_cycle_reads_the_live_display_layout() {
    // Public #748: a monitor moved after startup. The session refreshes the
    // layout before it reads bounds, so the frame's region follows the
    // monitor instead of the startup coordinates (Private mode found no
    // target window there before).
    use freefall_client_core::backend::{Capture, Frame};
    use freefall_client_core::privacy::{CapturePlan, WindowInfo};
    use std::cell::Cell;
    use std::rc::Rc;

    struct Moving {
        inner: fakes::FakeCapture,
        /// Where the OS has the monitor now; `live` catches up on refresh.
        os: Rc<Cell<[f64; 2]>>,
        live: [f64; 2],
    }

    impl Capture for Moving {
        fn refresh(&mut self) {
            self.live = self.os.get();
        }
        fn displays(&self) -> Vec<DisplayInfo> {
            vec![DisplayInfo {
                origin: self.live,
                ..self.inner.display.clone()
            }]
        }
        fn display_bounds(&self, _display: u32) -> Option<[f64; 4]> {
            let d = &self.inner.display;
            Some([self.live[0], self.live[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            // Windows are always read live, as on Windows.
            let o = self.os.get();
            vec![WindowInfo {
                owner: APP,
                rect: [o[0] + 10.0, o[1] + 10.0, 400.0, 300.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.inner.grab(display, plan)
        }
    }

    let os = Rc::new(Cell::new([0.0, 0.0]));
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, _h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Moving {
        inner: fakes::FakeCapture {
            owner: Some(APP),
            ..Default::default()
        },
        os: os.clone(),
        live: [0.0, 0.0],
    });
    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([2.0, 2.0, 416.0, 316.0])
    );
    brain.expect("ax.elements");

    // The user moves the monitor 1280 points right and 200 down. The
    // window keeps its place on it; the region (8 points of padding)
    // follows.
    os.set([1280.0, 200.0]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([1282.0, 202.0, 416.0, 316.0])
    );
}

#[test]
fn session_create_carries_the_platform() {
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(
        ClientConfig::new("freefall-windows/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["platform"], json!("windows"));
    let (_, mut brain2) = {
        let (client_end, brain_end) = mem_pair();
        let mut b = Brain(brain_end);
        b.say("session.created", json!({"session": "s_2", "brain": "freefall/0.2"}));
        let mut c = Client::new(
            ClientConfig::new("freefall-test/0.1"),
            client_end,
            fakes::backends(None).0,
        );
        c.start(Duration::from_secs(1)).unwrap();
        (c, b)
    };
    assert_eq!(
        brain2.expect("session.create").get("platform"),
        None,
        "absent means macos"
    );
}

fn drive_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, handles)
}

fn cmd(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"})
}

/// A monitor that hands out one batch of user events per poll, in order.
fn monitor(polls: Vec<Vec<UserEvent>>) -> Box<dyn FnMut() -> Vec<UserEvent>> {
    let mut polls = polls.into_iter();
    Box::new(move || polls.next().unwrap_or_default())
}

const CLICK: UserEvent = UserEvent {
    kind: UserEventKind::MouseDown,
    tag: 0,
    t: 1.0,
};

fn esc(t: f64) -> UserEvent {
    UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    }
}

#[test]
fn escape_twice_releases_what_the_agent_holds() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "hold control"), cmd("c2", "hold mouse")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.held.borrow().names(), ["control", "mouse_left"]);
    c.on_user_event(esc(1.0)).unwrap();
    // The first Esc while the agent holds keys is already a takeover: it lets go.
    let first = brain.expect("computer.input.nack");
    assert_eq!(first["scope"], json!("user-input"));
    assert_eq!(first["released"], json!(["control", "mouse_left"]));
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("escape"));
    assert!(h.held.borrow().is_empty());
    let posted = h.posted.borrow();
    let tail: Vec<String> = posted.iter().rev().take(2).map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        tail,
        ["key_up control", "mouse_up left"],
        "button up, then the key, actually posted"
    );
}

#[test]
fn a_stop_mid_drag_lets_go_where_the_button_went_down() {
    // Esc twice, a takeover or exit while the agent drags: letting go over
    // whatever the pointer was dragged onto would fire it.
    let lines = ["move 10 72", "hold mouse", "move 640 360"];
    for stop in ["esc", "exit"] {
        let (mut c, mut brain, h) = drive_session();
        let batch: Vec<Value> = lines
            .iter()
            .enumerate()
            .map(|(i, l)| cmd(&format!("c{i}"), l))
            .collect();
        let r = command(&mut brain, &mut c, json!(batch));
        assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
        let down = h.posted.borrow()[0].1.to_string(); // the move before the button went down
        if stop == "esc" {
            c.on_user_event(esc(1.0)).unwrap();
        } else {
            drop(c);
        }
        let posted = h.posted.borrow();
        let tail: Vec<String> = posted.iter().rev().take(2).rev().map(|(_, e)| e.to_string()).collect();
        assert_eq!(tail, [down.as_str(), "mouse_up left"], "{stop}");
        assert!(h.held.borrow().is_empty());
    }
    // The brain's own `release all` ends the drag where the pointer is.
    let (mut c, mut brain, h) = drive_session();
    let mut batch: Vec<Value> = lines
        .iter()
        .enumerate()
        .map(|(i, l)| cmd(&format!("c{i}"), l))
        .collect();
    batch.push(cmd("c9", "release all"));
    command(&mut brain, &mut c, json!(batch));
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(posted.len(), 4, "{posted:?}"); // no move back
    assert_eq!(posted[3], "mouse_up left");
}

#[test]
fn takeover_fires_while_a_batch_runs_and_the_rest_never_runs() {
    let (mut c, mut brain, h) = drive_session();
    // Nothing before c1; the user clicks before c2.
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "press a"), cmd("c3", "press b")]}),
    );
    c.pump(T).unwrap();
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        nack,
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results[0]["ok"], json!(true));
    for r in &results[1..] {
        assert_eq!(r["error"], json!("bad_command: interrupted by the user"));
    }
    let keys: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        keys,
        ["key_down shift", "key_up shift"],
        "c2 and c3 never posted, shift let go"
    );
}

#[test]
fn escape_twice_mid_batch_stops_before_the_next_command_in_any_mode() {
    // Background: takeover is off, Esc twice still stops the batch at once.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", 10), bg("c2", 20), bg("c3", 30)]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": ["c2", "c3"], "released": []})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(
        results.iter().map(|r| r["ok"].as_bool().unwrap()).collect::<Vec<_>>(),
        [true, false, false]
    );
    assert!(c.stopped());
    assert_eq!(h.posted.borrow().len(), 5, "only c1's move, rest, down, hold and up");
    // Every later batch is refused.
    let r = command(&mut brain, &mut c, json!([bg("c4", 40)]));
    assert_eq!(r[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(h.posted.borrow().len(), 5);
}

#[test]
fn the_runner_loop_sees_takeover_while_the_agent_holds_a_key() {
    // Between brain messages nothing is in flight; a held key still makes the agent busy.
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["released"], json!(["control"]));
    assert!(h.held.borrow().is_empty());
    // Nothing held, nothing in flight: a click is the user's own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
}

#[test]
fn background_mode_never_takes_over_but_esc_twice_still_stops() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK], vec![CLICK]]));
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c1", "click 10 10"), bg("c2", "click 20 20")]),
    );
    assert!(
        r.iter().all(|r| r["ok"] == json!(true)),
        "the user keeps working elsewhere: {r:?}"
    );
    assert_eq!(h.posted.borrow().len(), 10);
    c.set_user_monitor(monitor(vec![vec![esc(2.0), esc(2.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

#[test]
fn a_failed_post_releases_and_so_do_release_all_and_exit() {
    let (mut c, mut brain, h) = drive_session();
    // Windows cuts the post short after the first event of `press control+c`.
    *h.fail_after.borrow_mut() = Some(1);
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.held.borrow().is_empty(), "control was let go");
    assert!(
        h.released.borrow().contains(&vec!["control".to_string()]),
        "{:?}",
        h.released.borrow()
    );
    assert_eq!(h.posted.borrow().last().unwrap().1.to_string(), "key_up control");
    // `release all` lets go of everything.
    command(&mut brain, &mut c, json!([cmd("c2", "hold shift")]));
    let r = command(&mut brain, &mut c, json!([cmd("c3", "release all")]));
    assert_eq!(r[0]["observed"]["released"], json!(["shift"]));
    // Exit (or an error unwinding the client) lets go too.
    command(&mut brain, &mut c, json!([cmd("c4", "hold option")]));
    drop(c);
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["option".to_string()]);
    assert!(h.held.borrow().is_empty());
}

#[test]
fn open_is_planned_in_dry_run_and_never_leaves_the_target() {
    let open = |name: &str, mode: &str| json!([{"cmd_id": "c1", "line": format!("open \"{name}\""), "frame_seq": 1, "mode": mode}]);
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let r = command(&mut brain, &mut c, open("Notepad", "dry-run"));
    assert_eq!(r[0]["observed"], json!({"via": "dry-run", "planned": ["open"]}));
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let r = command(&mut brain, &mut c, open("Notepad", "background"));
    assert_eq!(r[0]["error"], json!("off_target_app"));
    let r = command(&mut brain, &mut c, open("fixtureapp.exe", "background"));
    assert_eq!(
        r[0]["error"],
        json!("bad_command: this client cannot open apps or folders yet")
    );
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn a_private_batch_reports_focus_after_its_last_command_but_dry_run_does_not() {
    use freefall_client_core::backend::FocusInfo;
    let (mut c, mut brain, h) = session(Mode::Background, true);
    *h.focus.borrow_mut() = Some(FocusInfo {
        role: "field".into(),
        title: "Text editor".into(),
        context: None,
        page: false,
    });
    let line = |id: &str, l: &str| json!({"cmd_id": id, "line": l, "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [line("c1", "say \"a\""), line("c2", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    let s = brain.expect("client.state");
    assert_eq!(
        s["ax_focus"],
        json!({"role": "field", "title": "Text editor", "after_cmd": "c2"})
    );
    assert_eq!(s["frontmost_app"], Value::Null, "the fake probe knows no frontmost app");
    assert!(s.get("drive_consent").is_none(), "only drive mode reports consent");

    // No focus to report: the state is still sent, without ax_focus (the
    // brain then treats focus as unknown and asks before Space or Return).
    *h.focus.borrow_mut() = None;
    brain.say("computer.commands", json!({"cmds": [line("c3", "say \"c\"")]}));
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    assert!(brain.expect("client.state").get("ax_focus").is_none());

    // Dry run and full screen send no state after a batch.
    for (mode, private) in [(Mode::DryRun, true), (Mode::Background, false)] {
        let (mut c, mut brain, _) = session(mode, private);
        let m = mode.as_str();
        brain.say(
            "computer.commands",
            json!({"cmds": [{"cmd_id": "c1", "line": "say \"a\"", "frame_seq": 1, "mode": m}]}),
        );
        c.pump(T).unwrap();
        brain.expect("computer.command.results");
        assert!(brain.idle(), "{m} private={private}");
    }
}

#[test]
fn frames_report_the_focus_when_it_changes_and_only_then() {
    use freefall_client_core::backend::FocusInfo;
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let focus = |title: &str| {
        Some(FocusInfo {
            role: "field".into(),
            title: title.into(),
            context: None,
        page: false,
        })
    };
    // Everything one capture sends: (type, data) until the client is quiet.
    let frame = |c: &mut Client<MemTransport>, brain: &mut Brain| -> Vec<(String, Value)> {
        assert!(c.capture_once().unwrap());
        let mut out = Vec::new();
        loop {
            match brain.0.recv(Duration::from_millis(20)).unwrap() {
                None => return out,
                Some(Incoming::Text(t)) => {
                    let v: Value = serde_json::from_str(&t).unwrap();
                    out.push((v["type"].as_str().unwrap().to_string(), v["data"].clone()));
                }
                Some(Incoming::Binary(_)) => out.push(("media".into(), Value::Null)),
                Some(Incoming::Closed) => panic!("closed"),
            }
        }
    };
    let states = |sent: &[(String, Value)]| -> Vec<Value> {
        sent.iter()
            .filter(|(k, _)| k == "client.state")
            .map(|(_, d)| d.clone())
            .collect()
    };
    *h.focus.borrow_mut() = focus("Name");
    // The first frame reports, without after_cmd: nothing has run yet.
    let s = states(&frame(&mut c, &mut brain));
    assert_eq!(
        s,
        vec![
            json!({"held": [], "frontmost_app": null, "pointer": {"x": 0.0, "y": 0.0},
        "ax_focus": {"role": "field", "title": "Name"}})
        ]
    );
    // Same focus: the next frame sends no state.
    assert!(states(&frame(&mut c, &mut brain)).is_empty());
    // The user (or the app) moved focus: the next frame reports it.
    *h.focus.borrow_mut() = focus("Search");
    let s = states(&frame(&mut c, &mut brain));
    assert_eq!(s.len(), 1);
    assert_eq!(s[0]["ax_focus"]["title"], json!("Search"));
    // Echo: right after a command, every frame reports (the brain trusts a
    // report only once it came 1.2 s after a focus move), naming the command.
    brain.say(
        "computer.commands",
        json!({"cmds": [{"cmd_id": "c1", "line": "say \"a\""}]}),
    );
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    brain.expect("client.state"); // the report after the batch
    for _ in 0..2 {
        let s = states(&frame(&mut c, &mut brain));
        assert_eq!(s.len(), 1, "a report with each frame after a command");
        assert_eq!(s[0]["ax_focus"]["after_cmd"], json!("c1"));
    }
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding { pid: 7, start_time: 7 };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn a_wait_holds_back_later_commands_and_the_session_stays_responsive() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let ids = |v: Value| -> Vec<Value> {
        let results = v["results"].as_array().unwrap();
        results.iter().map(|r| r["cmd_id"].clone()).collect()
    };
    let start = Instant::now();
    let line = |id: &str, line: &str| json!({"cmd_id": id, "line": line});
    brain.say(
        "computer.commands",
        json!({"cmds": [line("c1", "say \"a\""), line("c2", "wait 150"), line("c3", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    assert_eq!(ids(brain.expect("computer.command.results")), ["c1"]);
    // Frames, queries and more commands are handled while it waits.
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    brain.expect("ax.result");
    brain.say("computer.commands", json!({"cmds": [line("c4", "say \"c\"")]}));
    c.pump(T).unwrap();
    assert!(brain.idle(), "c4 keeps its place in the queue");
    while c.results.len() < 4 {
        c.pump(Duration::from_secs(5)).unwrap(); // returns when the wait is over, not after 5 s
    }
    let took = start.elapsed();
    assert!(
        took >= Duration::from_millis(150) && took < Duration::from_secs(3),
        "{took:?}"
    );
    assert_eq!(ids(brain.expect("computer.command.results")), ["c2", "c3", "c4"]);
}

#[test]
fn stop_cuts_a_wait_short_and_drops_what_follows() {
    let batch = json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "wait 60"), cmd("c3", "press a")]});
    let (mut c, mut brain, h) = drive_session();
    brain.say("computer.commands", batch.clone());
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    assert_eq!(c.on_user_event(CLICK).unwrap(), Decision::Interrupt);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let refused = brain.expect("computer.command.results")["results"].clone();
    assert_eq!(refused[1]["error"], json!("bad_command: interrupted by the user"));

    // The brain ends the task: nothing is sent back, and Shift comes up.
    brain.say("computer.commands", batch);
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    brain.say("computer.label.updated", json!({"label": "Paused"}));
    std::thread::sleep(Duration::from_millis(80)); // the wait is over too, but the task ended first
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    assert!(brain.idle());
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    let once = ["key_down shift", "key_up shift"];
    assert_eq!(posted, [once, once].concat(), "never `press a`");
}

/// Echo: a client started by the owner launcher proves the token and
/// accepts only a brain that proves it back; the token never crosses the
/// socket. `brain_proof` turns the client's nonce into the brain's answer.
fn owner_session(
    brain_proof: fn(&str) -> Option<String>,
) -> (Result<SessionCreated, String>, Value, Client<MemTransport>) {
    use freefall_client_core::owner::OwnerToken;
    let (client_end, brain_end) = mem_pair();
    let (backends, _handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.owner_token = OwnerToken::new(TOKEN).map(|t| t.secret().to_string());
    let brain = std::thread::spawn(move || {
        let mut brain = Brain(brain_end);
        let create = brain.expect("session.create");
        let nonce = create["owner_nonce"].as_str().unwrap_or_default().to_string();
        let mut data = json!({"session": "s_1", "brain": "freefall/0.2"});
        if let Some(p) = brain_proof(&nonce) {
            data["owner_proof"] = json!(p);
        }
        brain.say("session.created", data);
        (create, brain)
    });
    let mut c = Client::new(cfg, client_end, backends);
    let created = c.start(Duration::from_secs(2));
    let (create, _brain) = brain.join().unwrap();
    (created, create, c)
}

const TOKEN: &str = "test-owner-token-0123456789abcdef0123";

fn brain_side(nonce: &str) -> Option<String> {
    use freefall_client_core::owner::{BRAIN_ROLE, OwnerToken};
    Some(OwnerToken::new(TOKEN).unwrap().proof(BRAIN_ROLE, nonce))
}

#[test]
fn the_owner_client_proves_its_token_without_sending_it() {
    use freefall_client_core::owner::{APP_ROLE, OwnerToken};
    let (created, create, c) = owner_session(brain_side);
    assert!(created.is_ok(), "{created:?}");
    assert!(!c.stopped());
    let nonce = create["owner_nonce"].as_str().unwrap();
    assert_eq!(nonce.len(), 64);
    assert_eq!(
        create["owner_proof"],
        json!(OwnerToken::new(TOKEN).unwrap().proof(APP_ROLE, nonce))
    );
    assert_eq!(create["drive_consent"], json!(true));
    assert!(
        !create.to_string().contains(TOKEN),
        "the token itself never crosses the socket"
    );
}

#[test]
fn a_brain_without_the_owner_proof_gets_nothing() {
    for wrong in [
        (|_: &str| None) as fn(&str) -> Option<String>,
        |_: &str| Some("0".repeat(64)),
        // The client's own proof echoed back is not the brain's.
        |n: &str| {
            use freefall_client_core::owner::{APP_ROLE, OwnerToken};
            Some(OwnerToken::new(TOKEN).unwrap().proof(APP_ROLE, n))
        },
    ] {
        let (created, _create, mut c) = owner_session(wrong);
        assert!(created.unwrap_err().contains("did not prove"));
        assert!(c.stopped());
        assert!(!c.capture_once().unwrap(), "no frame after a failed proof");
    }
}

#[test]
fn a_client_without_a_token_sends_no_owner_fields() {
    let (_c, _brain, _h) = session(Mode::Background, false);
    // session() already took session.create; check a fresh one.
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(
        ClientConfig::new("freefall-test/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert!(create.get("owner_nonce").is_none() && create.get("owner_proof").is_none());
}

/// Echo: with a launcher, `open` goes to the backend: an app or a link in
/// full screen, Drive brings it forward; Private mode keeps the target rule
/// and passes a link on with the target (the backend opens it only in a
/// browser target); a refused scheme never reaches the backend.
#[test]
fn open_reaches_the_launcher_with_the_macos_rules() {
    let open = |name: &str, mode: &str| json!([{"cmd_id": "c1", "line": format!("open \"{name}\""), "frame_seq": 1, "mode": mode}]);
    let (mut c, mut brain, h) = drive_session();
    *h.open_works.borrow_mut() = true;
    let r = command(&mut brain, &mut c, open("Google Chrome", "drive"));
    assert_eq!(
        r[0]["observed"],
        json!({"via": "shell", "open": "app", "opened_app": "Google Chrome"})
    );
    let r = command(&mut brain, &mut c, open("https://www.youtube.com", "drive"));
    assert_eq!(r[0]["observed"]["open"], json!("url"));
    let r = command(&mut brain, &mut c, open("file:///C:/Windows", "drive"));
    assert_eq!(r[0]["error"], json!("open_scheme_refused"));
    assert_eq!(h.opened.borrow().len(), 2);
    assert!(h.opened.borrow().iter().all(|o| o.activate && o.target.is_none()));
    assert!(h.posted.borrow().is_empty(), "open posts no input");

    let (mut c, mut brain, h) = session(Mode::Background, true);
    *h.open_works.borrow_mut() = true;
    let r = command(&mut brain, &mut c, open("Notepad", "background"));
    assert_eq!(r[0]["error"], json!("off_target_app"));
    command(&mut brain, &mut c, open("https://example.com", "background"));
    let r = command(&mut brain, &mut c, open("FixtureApp", "background"));
    assert_eq!(r[0]["observed"]["open"], json!("app"));
    let opened = h.opened.borrow();
    assert_eq!(opened.len(), 2);
    assert_eq!(opened[0].target, Some(APP));
    assert_eq!(opened[0].target_name.as_deref(), Some("FixtureApp"));
    assert!(!opened[1].activate, "background never brings it forward");
}

#[test]
fn a_client_that_can_open_says_so_in_session_create() {
    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(None);
    *h.open_works.borrow_mut() = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(ClientConfig::new("freefall-test/0.1"), client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let caps = brain.expect("session.create")["capabilities"].clone();
    assert!(caps.as_array().unwrap().contains(&json!("open")), "{caps}");
}

/// Echo: in full screen the focus of the app in front is reported, as on
/// macOS; with no known front app nothing is sent.
#[test]
fn full_screen_reports_the_front_apps_focus() {
    use freefall_client_core::backend::FocusInfo;
    let (mut c, mut brain, h) = drive_session();
    *h.focus.borrow_mut() = Some(FocusInfo {
        role: "field".into(),
        title: "Search".into(),
        context: None,
        page: false,
    });
    // No front app known: no state.
    let r = command(&mut brain, &mut c, json!([cmd("c1", "move 5 5")]));
    assert_eq!(r[0]["ok"], json!(true));
    assert!(brain.idle(), "nothing more without a known front app");
    // Chrome in front: its search box is reported after the batch, and the
    // app is still not named (full screen names no app, upstream rule).
    *h.front.borrow_mut() = Some(TargetBinding { pid: 99, start_time: 3 });
    brain.say("computer.commands", json!({ "cmds": [cmd("c2", "move 6 6")] }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    let s = brain.expect("client.state");
    assert_eq!(s["ax_focus"]["title"], json!("Search"));
    assert_eq!(s["ax_focus"]["after_cmd"], json!("c2"));
    assert!(s.get("frontmost_app").is_none_or(|v| v.is_null()));
}

// ------------------------------------------------ Echo: confirmations on screen
fn confirm_session(
    script: Vec<Option<freefall_client_core::safety::ConfirmAnswer>>,
) -> (Client<MemTransport>, Brain, fakes::FakeConfirmer) {
    let (mut c, brain, _h) = drive_session();
    let confirmer = fakes::FakeConfirmer::default();
    *confirmer.script.borrow_mut() = script;
    c.set_confirmer(Box::new(confirmer.clone()));
    (c, brain, confirmer)
}

fn ask(brain: &mut Brain, c: &mut Client<MemTransport>, id: &str) {
    brain.say(
        "confirm.request",
        json!({"confirm_id": id, "summary": "press return (Send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
}

#[test]
fn a_confirmation_answered_on_screen_goes_to_the_brain() {
    use freefall_client_core::safety::ConfirmAnswer::*;
    let (mut c, mut brain, f) = confirm_session(vec![Some(Approved), Some(Denied), Some(TimedOut)]);
    for (id, want, by) in [("k1", true, "pc"), ("k2", false, "pc"), ("k3", false, "timeout")] {
        ask(&mut brain, &mut c, id);
        c.pump(Duration::from_millis(10)).unwrap();
        let r = brain.expect("confirm.reply");
        assert_eq!(r, json!({"confirm_id": id, "approved": want}));
        assert_eq!(c.confirms.last().unwrap(), &(id.to_string(), want, by.to_string()));
    }
    // Eve's branch: it stays the 60 s that the brain asks for.
    assert_eq!(f.asked.borrow()[0], ("press return (Send)".to_string(), 60.0));
    assert!(c.pending_confirms().is_empty());
}

#[test]
fn the_first_answer_wins_and_the_dialog_closes() {
    let (mut c, mut brain, f) = confirm_session(vec![None]);
    ask(&mut brain, &mut c, "k1");
    c.pump(Duration::from_millis(10)).unwrap();
    assert!(brain.idle(), "no reply while the question is open");
    assert_eq!(c.pending_confirms(), ["k1"]);
    // Another client answers first: the reply goes out and the dialog closes.
    assert!(c.answer_confirm("k1", true, "phone").unwrap());
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": true})
    );
    assert_eq!(*f.closed.borrow(), 1);
    // A late second answer changes nothing.
    assert!(!c.answer_confirm("k1", false, "pc").unwrap());
    c.pump(Duration::from_millis(10)).unwrap();
    assert!(brain.idle());
    assert_eq!(c.confirms, [("k1".to_string(), true, "phone".to_string())]);
}

// ------------------------------- Eve's branch: the question when Echo starts
#[test]
fn only_its_own_pill_answers_the_question_at_start() {
    let (mut c, mut brain, f) = confirm_session(vec![None]);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "session-ok-1", "summary": "May Echo", "countdown_s": 120}),
    );
    c.pump(T).unwrap();
    // It comes as its own kind of question and stays longer than the others.
    assert_eq!(*f.at_start.borrow(), ["May Echo"]);
    assert_eq!(f.asked.borrow()[0].1, 120.0);
    for by in ["phone", "voice", "pc"] {
        assert!(!c.answer_confirm("session-ok-1", true, by).unwrap());
    }
    // The end of a task leaves it on the screen; another question is not kept.
    f.script.borrow_mut().push(None);
    ask(&mut brain, &mut c, "k1");
    assert_eq!(c.pending_confirms(), ["session-ok-1", "k1"]);
    brain.say("computer.label.updated", json!({"label": "Listening"}));
    c.pump(T).unwrap();
    assert_eq!(c.pending_confirms(), ["session-ok-1"]);
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    assert!(brain.idle());
}

#[test]
fn a_click_on_the_question_at_start_goes_to_the_brain() {
    use freefall_client_core::safety::ConfirmAnswer::*;
    let (mut c, mut brain, _f) = confirm_session(vec![Some(Approved)]);
    ask(&mut brain, &mut c, "session-ok-1");
    c.pump(Duration::from_millis(10)).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "session-ok-1", "approved": true})
    );
    assert_eq!(c.confirms, [("session-ok-1".to_string(), true, "pc".to_string())]);
}

#[test]
fn esc_twice_closes_the_question_at_start_without_a_yes() {
    let (mut c, mut brain, f) = confirm_session(vec![None]);
    ask(&mut brain, &mut c, "session-ok-1");
    c.on_user_event(esc(1.0)).unwrap();
    c.on_user_event(esc(1.1)).unwrap();
    c.pump(Duration::from_millis(10)).unwrap();
    assert_eq!(*f.closed.borrow(), 1);
    assert_eq!(c.confirms, [("session-ok-1".to_string(), false, "stop".to_string())]);
}

#[test]
fn esc_twice_answers_every_open_question_no() {
    let (mut c, mut brain, f) = confirm_session(vec![None]);
    ask(&mut brain, &mut c, "k1");
    c.on_user_event(esc(1.0)).unwrap();
    c.on_user_event(esc(1.1)).unwrap();
    assert!(c.stopped());
    c.pump(Duration::from_millis(10)).unwrap();
    let r = loop {
        let (k, d) = brain.next();
        if k == "confirm.reply" {
            break d;
        }
    };
    assert_eq!(r, json!({"confirm_id": "k1", "approved": false}));
    assert_eq!(*f.closed.borrow(), 1);
    assert_eq!(c.confirms[0].2, "stop");
    // After the stop a new question is never shown: no, by policy.
    ask(&mut brain, &mut c, "k2");
    assert_eq!(f.asked.borrow().len(), 1);
}

#[test]
fn confirm_wait_follows_the_macos_rule() {
    use freefall_client_core::safety::confirm_wait;
    // Eve's branch: a question stays 60 s, what the brain asks for (dispatch.py).
    assert_eq!(confirm_wait(60.0, freefall_client_core::safety::CONFIRM_LIMIT_S), 60.0);
    assert_eq!(confirm_wait(600.0, freefall_client_core::safety::CONFIRM_LIMIT_S), 60.0);
    assert_eq!(confirm_wait(60.0, 10.0), 10.0);
    assert_eq!(confirm_wait(5.0, 10.0), 5.0);
    assert_eq!(confirm_wait(0.0, 10.0), 10.0);
    assert_eq!(confirm_wait(f64::NAN, 0.0), 10.0);
}

/// Echo: the companion shows the label, flies to each pointer target as
/// the line runs (keys fly nowhere), says what the agent says, and shows
/// the end of the task.
#[test]
fn the_companion_follows_the_task() {
    let (mut c, mut brain, _h) = drive_session();
    let o = fakes::FakeOverlay::default();
    c.set_overlay(Box::new(o.clone()));
    brain.say(
        "computer.label.updated",
        json!({"label": "Working", "detail": "Clicking"}),
    );
    c.pump(T).unwrap();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "click 10 20"), cmd("c2", "press return")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    brain.say("say", json!({"text": "Done for you"}));
    c.pump(T).unwrap();
    brain.say("task.updated", json!({"task_id": 1, "state": "done", "title": "t"}));
    c.pump(T).unwrap();
    let shown = o.shown.borrow().clone();
    assert_eq!(shown[0], "label Working Clicking");
    assert!(shown[1].starts_with("fly "), "{shown:?}");
    assert_eq!(shown.iter().filter(|s| s.starts_with("fly")).count(), 1, "{shown:?}");
    assert_eq!(&shown[2..], ["say Done for you", "finish true"]);
}

/// Echo: the click waits for the companion to land, and a user who takes the
/// mouse during that wait stops it before anything is posted.
#[test]
fn a_click_waits_for_the_companion_and_a_takeover_stops_it() {
    for takeover in [false, true] {
        let (mut c, mut brain, h) = drive_session();
        let o = fakes::FakeOverlay {
            flight: Duration::from_millis(60),
            ..Default::default()
        };
        c.set_overlay(Box::new(o.clone()));
        if takeover {
            c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
        }
        brain.say("computer.commands", json!({"cmds": [cmd("c1", "click 10 20")]}));
        let sent = std::time::Instant::now();
        c.pump(T).unwrap();
        assert!(h.posted.borrow().is_empty(), "nothing is posted before the landing");
        while h.posted.borrow().is_empty() && sent.elapsed() < Duration::from_millis(400) {
            c.pump(Duration::from_millis(10)).unwrap();
        }
        let flights = o.shown.borrow().iter().filter(|s| s.starts_with("fly")).count();
        assert_eq!(flights, 1);
        if takeover {
            assert!(h.posted.borrow().is_empty(), "the user took the mouse: no click");
        } else {
            assert!(sent.elapsed() >= Duration::from_millis(60));
            assert!(!h.posted.borrow().is_empty());
        }
    }
}

/// Echo: a full-screen session that acts sends the element table of the
/// app in front, and its element lines act on that app; with no app known in
/// front, no table goes out.
#[test]
fn full_screen_sends_the_front_apps_elements() {
    let (mut c, mut brain, h) = drive_session();
    h.tree.borrow_mut().push(button("Equals", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert!(brain.idle(), "no table without a known front app");

    *h.front.borrow_mut() = Some(APP);
    h.tree.borrow_mut().push(button("Plus", [100, 100, 80, 30], true));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    let titles: Vec<&Value> = table["elements"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| &e["title"])
        .collect();
    assert!(
        titles.contains(&&json!("Equals")) && titles.contains(&&json!("Plus")),
        "{table}"
    );
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "drive", "element": {"table": "t1", "n": 1}}]),
    );
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c2", "line": "press #1", "frame_seq": 2, "mode": "drive", "element": {"table": "t9", "n": 1}}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
}

/// Echo: after a batch the client watches the screen and marks the first
/// frame that shows it at rest: after it changed and held still, or after it
/// never changed for a while. Small changes (a caret) do not count.
#[test]
fn a_frame_after_the_screen_settles_is_marked_settled() {
    let frame = |brain: &mut Brain, c: &mut Client<MemTransport>| {
        assert!(c.capture_once().unwrap());
        brain.expect("media");
        brain.expect("media.frame.meta")
    };
    let (mut c, mut brain, h) = drive_session();
    assert!(!c.settling());
    let r = command(&mut brain, &mut c, json!([cmd("c1", "move 5 5")]));
    assert_eq!(r[0]["ok"], json!(true));
    assert!(c.settling());
    h.changes
        .borrow_mut()
        .extend([vec![0, 0, 600, 400], vec![10, 10, 4, 20]]);
    assert!(frame(&mut brain, &mut c).get("settled").is_none(), "it just changed");
    assert!(
        frame(&mut brain, &mut c).get("settled").is_none(),
        "a caret blink is not rest, but too soon"
    );
    std::thread::sleep(Duration::from_millis(120));
    h.changes.borrow_mut().push_back(vec![]);
    assert_eq!(frame(&mut brain, &mut c)["settled"], json!(true));
    assert!(!c.settling());

    // No change at all: settled once SETTLE_FIRST_S passed, not before.
    command(&mut brain, &mut c, json!([cmd("c2", "move 6 6")]));
    h.changes.borrow_mut().push_back(vec![]);
    assert!(frame(&mut brain, &mut c).get("settled").is_none());
    std::thread::sleep(Duration::from_millis(520));
    h.changes.borrow_mut().push_back(vec![]);
    assert_eq!(frame(&mut brain, &mut c)["settled"], json!(true));
}

#[test]
fn echo_agent_voice_waits_for_the_player_and_other_media_is_ignored() {
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    let pcm: Vec<u8> = (0..96u8).collect();
    brain
        .0
        .send_binary(media::encode(media::MediaKind::VoiceOut, 1.0, 1, &pcm))
        .unwrap();
    brain
        .0
        .send_binary(media::encode(media::MediaKind::ScreenFrame, 1.0, 2, b"jpeg"))
        .unwrap();
    brain.0.send_binary(vec![9, 9]).unwrap();
    for _ in 0..3 {
        c.pump(T).unwrap();
    }
    assert_eq!(c.voice_out.len(), 1);
    assert_eq!(c.voice_out[0], pcm);
}

#[test]
fn phone_points_only_for_successful_pointer_posts() {
    let (mut c, mut brain, _) = drive_session();
    c.action_points = Some(Vec::new());
    command(
        &mut brain,
        &mut c,
        json!([
            cmd("a", "click 10 20"),
            cmd("b", "press enter"),
            cmd("c", "drag 10 10 40 60"),
            cmd("d", "click 999999 1")
        ]),
    );
    let points = c.action_points.take().unwrap();
    assert_eq!(points.len(), 2);
    assert_eq!(points[1]["x"], 40);
    assert_eq!(points[1]["y"], 60);
    assert_eq!(
        points[0],
        json!({"ev":"action.point", "x":10, "y":20, "w":1, "h":1, "screen_w":1280, "screen_h":800})
    );
}

fn mouse_moves(c: &mut Client<MemTransport>, from: f64, seconds: f64) -> Vec<Decision> {
    let n = (seconds / 0.05).round() as i32;
    let at = |i: i32| UserEvent { kind: UserEventKind::MouseMove, tag: 0, t: from + f64::from(i) * 0.05 };
    (0..=n).map(|i| c.on_user_event(at(i)).unwrap()).collect()
}

/// What the brain sends when the user speaks a request.
fn spoken(c: &mut Client<MemTransport>, b: &mut Brain) {
    b.say("live.activity", json!({"who":"user","active":true}));
    b.say("live.activity", json!({"who":"agent","active":true}));
    b.say("live.transcript", json!({"role":"user","text":"open whatsapp","final":true}));
    b.say("live.activity", json!({"who":"user","active":false}));
    b.say("computer.label.updated", json!({"label":"Thinking"}));
    for _ in 0..5 {
        c.pump(T).unwrap();
    }
}

/// 2026-12-22: "open WhatsApp", a small move of the mouse while Echo thought, "Paused", request lost.
#[test]
fn a_move_never_pauses_a_spoken_request_before_its_first_input() {
    let (mut c, mut b, h) = drive_session();
    *h.open_works.borrow_mut() = true;
    let late = freefall_client_core::safety::clock() + 60.0; // long after the grace for the hand
    spoken(&mut c, &mut b);
    assert!(mouse_moves(&mut c, late, 3.0).iter().all(|d| *d == Decision::Ignore));
    // Opening something sends no input either.
    assert_eq!(command(&mut b, &mut c, json!([cmd("o", "open \"Notepad\"")]))[0]["ok"], true);
    assert!(mouse_moves(&mut c, late + 10.0, 3.0).iter().all(|d| *d == Decision::Ignore));
    // The first input: from now on a move that goes on is the user taking over.
    command(&mut b, &mut c, json!([cmd("a", "press a")]));
    assert!(mouse_moves(&mut c, late + 20.0, 3.0).contains(&Decision::Interrupt));
    b.expect("computer.input.nack");
    // The next spoken request starts afresh.
    b.say("computer.label.updated", json!({"label":"Paused"}));
    c.pump(T).unwrap();
    spoken(&mut c, &mut b);
    assert!(mouse_moves(&mut c, late + 30.0, 3.0).iter().all(|d| *d == Decision::Ignore));
}

#[test]
fn clicks_keys_and_esc_pause_a_spoken_request_at_once() {
    use UserEventKind::*;
    for kind in [MouseDown, Scroll, KeyDown { escape: false }, KeyDown { escape: true }] {
        let (mut c, mut b, _) = drive_session();
        spoken(&mut c, &mut b);
        let t = freefall_client_core::safety::clock();
        assert_eq!(c.on_user_event(UserEvent { kind, tag: 0, t }).unwrap(), Decision::Interrupt, "{kind:?}");
        b.expect("computer.input.nack");
    }
}

#[test]
fn the_hand_gets_its_moment_after_speech_too() {
    let (mut c, mut b, _) = drive_session();
    spoken(&mut c, &mut b);
    command(&mut b, &mut c, json!([cmd("a", "press a")]));
    // Still the movement from the moment of speaking, though Echo pressed a key already.
    let now = freefall_client_core::safety::clock();
    assert!(mouse_moves(&mut c, now, 1.2).iter().all(|d| *d == Decision::Ignore));
    assert!(mouse_moves(&mut c, now + 10.0, 1.2).contains(&Decision::Interrupt));
}

#[test]
fn work_nobody_asked_for_keeps_the_moves_counting() {
    let (mut c, mut b, _) = drive_session();
    command(&mut b, &mut c, json!([cmd("a", "press a")]));
    b.say("live.activity", json!({"who":"agent","active":true})); // no words of the user before it
    c.pump(T).unwrap();
    assert!(mouse_moves(&mut c, 100.0, 1.2).contains(&Decision::Interrupt));
}

#[test]
fn a_short_move_between_two_steps_does_not_pause() {
    let (mut c, mut b, _) = drive_session();
    command(&mut b, &mut c, json!([cmd("a", "press a")]));
    b.say("computer.label.updated", json!({"label":"Thinking"}));
    c.pump(T).unwrap();
    assert!(mouse_moves(&mut c, 100.0, 0.5).iter().all(|d| *d == Decision::Ignore));
    assert!(mouse_moves(&mut c, 101.0, 0.5).iter().all(|d| *d == Decision::Ignore), "it rested in between");
    assert!(mouse_moves(&mut c, 102.0, 1.0).contains(&Decision::Interrupt), "this one goes on");
}

#[test]
fn a_move_while_a_line_waits_to_run_pauses_at_once() {
    let (mut c, mut b, h) = drive_session();
    b.say("computer.commands", json!({"cmds": [cmd("a", "press a"), cmd("b", "wait 5000"), cmd("c", "press c")]}));
    c.pump(T).unwrap();
    let sent = h.posted.borrow().len();
    assert_eq!(mouse_moves(&mut c, 100.0, 0.1), [Decision::Ignore, Decision::Ignore, Decision::Interrupt]);
    c.pump(Duration::ZERO).unwrap();
    assert_eq!(h.posted.borrow().len(), sent, "c never runs");
}

#[test]
fn a_note_about_what_was_opened_reaches_the_brain() {
    let (mut c, mut b, h) = drive_session();
    *h.open_works.borrow_mut() = true;
    let line = cmd("o", "open \"https://example.com\"");
    assert_eq!(command(&mut b, &mut c, json!([line]))[0]["observed"], json!({"via": "shell", "open": "url"}));
    *h.open_note.borrow_mut() = Some(freefall_client_core::open::ALREADY_OPEN);
    let said = command(&mut b, &mut c, json!([line]))[0].clone();
    assert_eq!(said["ok"], true);
    assert_eq!(said["observed"]["note"], freefall_client_core::open::ALREADY_OPEN);
}

#[test]
fn takeover_between_steps() {
    let (mut c, mut b, _) = drive_session();
    command(&mut b, &mut c, json!([cmd("a", "press a")]));
    b.say("computer.label.updated", json!({"label":"Thinking"}));
    c.pump(T).unwrap();
    let mut event = UserEvent {
        kind: UserEventKind::MouseDown,
        tag: 0,
        t: 1.0,
    };
    assert_eq!(c.on_user_event(event).unwrap(), Decision::Interrupt);
    b.expect("computer.input.nack");
    b.say("live.activity", json!({"who":"agent","active":true}));
    b.say("computer.label.updated", json!({"label":"Listening"}));
    c.pump(T).unwrap();
    c.pump(T).unwrap();
    let moves = mouse_moves(&mut c, 10.0, 1.5);
    assert_eq!(moves.iter().filter(|d| **d == Decision::Interrupt).count(), 1);
    event.kind = UserEventKind::MouseMove;
    assert_eq!(c.on_user_event(event).unwrap(), Decision::Ignore);
    b.expect("computer.input.nack");
}

#[test]
fn the_hand_that_sent_the_request_does_not_pause_it() {
    let (mut c, mut b, _) = session(Mode::Drive, false);
    c.send_text("open notepad").unwrap();
    b.say("computer.label.updated", json!({"label":"Thinking"}));
    c.pump(T).unwrap();
    let mut event = UserEvent {
        kind: UserEventKind::MouseMove,
        tag: 0,
        t: 1.0,
    };
    for _ in 0..5 {
        assert_eq!(c.on_user_event(event).unwrap(), Decision::Ignore);
    }
    // A click takes over at once, moving hand or not.
    event.kind = UserEventKind::MouseDown;
    assert_eq!(c.on_user_event(event).unwrap(), Decision::Interrupt);
}

#[test]
fn guide_draws_commands_and_legacy_ink_and_escape_clears() {
    use freefall_client_core::overlay::{Ink, Overlay};
    use std::{cell::RefCell, rc::Rc};
    struct Canvas(Rc<RefCell<Vec<String>>>);
    impl Overlay for Canvas {
        fn supports_draw(&self) -> bool {
            true
        }
        fn label(&mut self, _: &str, _: Option<&str>) {}
        fn fly_to(&mut self, _: f64, _: f64) -> Duration {
            panic!()
        }
        fn say(&mut self, _: &str) {}
        fn finish(&mut self, _: bool) {}
        fn draw(&mut self, i: Ink) -> Result<(), String> {
            self.0.borrow_mut().push(i.shape);
            Ok(())
        }
        fn clear(&mut self) {
            self.0.borrow_mut().clear()
        }
    }
    let shapes = Rc::new(RefCell::new(Vec::new()));
    let (mut c, mut b, _) = session(Mode::Guide, false);
    c.set_overlay(Box::new(Canvas(shapes.clone())));
    c.capture_once().unwrap();
    b.expect("media");
    b.expect(ev::FRAME_META);
    b.say(
        "ink.draw",
        json!({"shape":"circle","params":{"x":10,"y":10,"w":28,"h":28}}),
    );
    c.pump(T).unwrap();
    let results = command(
        &mut b,
        &mut c,
        json!([
            {"cmd_id":"a","frame_seq":1,"line":"step 1 50 50 \"Here\""},
            {"cmd_id":"b","frame_seq":1,"line":"box 0 0 99999 99999"}
        ]),
    );
    assert_eq!(results[0]["ok"], true, "{results:?}");
    assert_eq!(results[1]["ok"], false);
    assert_eq!(*shapes.borrow(), ["circle", "step"]);
    c.on_user_event(UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t: 1.0,
    })
    .unwrap();
    assert!(shapes.borrow().is_empty());
}

#[test]
fn live_controls_keep_the_session() {
    let (mut c, mut b, _) = session(Mode::Drive, false);
    c.cancel_live_turn().unwrap();
    b.expect("live.cancel_turn");
    assert!(c.undo_live(0).is_err());
    c.undo_live(2).unwrap();
    assert_eq!(b.expect("live.undo")["steps"], 2);
    c.live_speak(true).unwrap();
    assert_eq!(b.expect("live.speak"), json!({"on": true}));
    c.stop_idle_live().unwrap();
    assert_eq!(b.expect("live.stop"), json!({"idle": true}));
    b.say("live.transcript", json!({"role":"agent","text":"Okay.","final":true,"working":true}));
    let said = c.pump(T).unwrap();
    assert!(matches!(said, Some(BrainEvent::LiveTranscript(t)) if t.working == Some(true)));
    assert!(!c.stopped());
}

#[test]
fn cancelled_confirmation_cannot_approve_a_replacement() {
    let (mut c, mut b, _) = confirm_session(vec![None]);
    ask(&mut b, &mut c, "old");
    b.say("computer.label.updated", json!({"label":"Listening"}));
    c.pump(T).unwrap();
    assert_eq!(b.expect("confirm.reply"), json!({"confirm_id":"old","approved":false}));
    assert!(!c.answer_confirm("old", true, "phone").unwrap());
}

#[test]
fn live_takeover_blocks_a_crossing_command_until_paused() {
    let (mut c, mut b, h) = drive_session();
    b.say("live.activity", json!({"who":"agent","active":true}));
    c.pump(T).unwrap();
    assert_eq!(c.on_user_event(CLICK).unwrap(), Decision::Interrupt);
    b.expect("computer.input.nack");
    let late = command(&mut b, &mut c, json!([cmd("late", "press a")]));
    assert_eq!(late[0]["ok"], false);
    assert!(h.posted.borrow().is_empty());
    b.say("computer.label.updated", json!({"label":"Paused"}));
    c.pump(T).unwrap();
    let fresh = command(&mut b, &mut c, json!([cmd("fresh", "press b")]));
    assert_eq!(fresh[0]["ok"], true);
}

/// A form as the client's own backend shows it: which field took what.
struct Form {
    nodes: Vec<AxNode>,
    filled: std::rc::Rc<std::cell::RefCell<Vec<(String, String)>>>,
}

impl freefall_client_core::backend::Accessibility for Form {
    fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<AxNode>, String> {
        Ok(self.nodes.clone())
    }
    fn act(&mut self, _: TargetBinding, _: &AxElement, _: &AxAction) -> Result<&'static str, String> {
        unreachable!()
    }
    fn fill(&mut self, _: TargetBinding, e: &AxElement, text: &str) -> Result<&'static str, String> {
        self.filled.borrow_mut().push((e.title.clone().unwrap(), text.into()));
        Ok("value")
    }
    fn fill_parts(&mut self, _: TargetBinding, boxes: &[&AxElement], text: &str) -> Option<Result<&'static str, String>> {
        let name = |e: &&AxElement| e.title.clone().unwrap();
        self.filled.borrow_mut().push((boxes.iter().map(name).collect::<Vec<_>>().join("+"), text.into()));
        name(&boxes[0]).starts_with("Hours").then(|| Err("parts: Hours Time=08 | Minutes Time=00".into()))
    }
}

/// `fill` with `fields` on a form of `sliders`: what the brain hears of each, and what was filled.
fn fill_form(sliders: &[(&str, bool)], fields: &[(&str, &str)]) -> (Vec<(String, String)>, Vec<(String, String)>) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, _h) = fakes::backends(Some(APP));
    let filled = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let node = |(i, (title, enabled)): (usize, &(&str, bool))| AxNode {
        role: "slider".into(),
        ..button(title, [10, 10 + 30 * i as i64, 50, 20], *enabled)
    };
    backends.ax = Box::new(Form { nodes: sliders.iter().enumerate().map(node).collect(), filled: filled.clone() });
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.scope = CaptureScope::Private { display: 1, binding: APP, name: "FixtureApp".into() };
    let mut b = Brain(brain_end);
    b.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    b.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !b.idle() {}
    let fill: Vec<Value> = fields.iter().map(|(n, t)| json!({"name": n, "text": t})).collect();
    b.say("ax.query", json!({"query_id": "q", "fill": fill}));
    c.pump(T).unwrap();
    let said = b.expect("ax.result")["filled"].as_array().unwrap().clone();
    let word = |v: &Value, k: &str| v[k].as_str().unwrap().to_string();
    let said = said.iter().map(|f| (word(f, "how"), word(f, "role"))).collect();
    (said, filled.take())
}

#[test]
fn a_time_field_is_filled_by_its_boxes_and_a_role_before_the_name_does_no_harm() {
    let s = |a: &str, b: &str| (a.to_string(), b.to_string());
    let time = [("Hours Time", true), ("Minutes Time", true), ("Guests", true)];
    // 2026-12-23: a table for four at 8 pm, and "Time" was "NOT found".
    let (said, filled) = fill_form(&time, &[("Time", "20:00"), ("slider Guests", "4"), ("Hours Time", "08"), ("Date", "x")]);
    let keys = s("parts", "Hours Time=08 | Minutes Time=00");
    assert_eq!(said, [keys, s("value", "slider"), s("value", "slider"), s("missing", "")]);
    assert_eq!(filled, [s("Hours Time+Minutes Time", "20:00"), s("Guests", "4"), s("Hours Time", "08")]);
    // Two sliders that only share a word, and two time fields: nothing is filled.
    let (said, filled) = fill_form(&[("Music volume", true), ("Voice volume", true)], &[("Volume", "20")]);
    assert_eq!((said, filled), (vec![s("missing", "")], vec![s("Music volume+Voice volume", "20")]));
    let two = [("Hours Start time", true), ("Minutes Start time", true), ("Hours End time", true), ("Minutes End time", true)];
    assert_eq!(fill_form(&two, &[("Time", "20:00")]), (vec![s("missing", "")], vec![]));
    // One that is greyed out is refused.
    let (said, _) = fill_form(&[("Hours Time", false), ("Minutes Time", false)], &[("Time", "20:00")]);
    assert_eq!(said, [s("refused", "slider")]);
}

/// Accept a move between refusals. Leave input classification to the session.
struct OffTargetInput {
    inner: Box<dyn Input>,
    error: &'static str,
}

impl Input for OffTargetInput {
    fn name(&self) -> &'static str {
        self.inner.name()
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if matches!(events, [PlannedEvent::MouseMove { .. }]) {
            self.inner.post(events, mode, target)
        } else {
            Err(self.error.into())
        }
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.inner.release_all()
    }
}

fn off_target_session(client: &str, mode: Mode, error: &'static str) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.input = Box::new(OffTargetInput {
        inner: backends.input,
        error,
    });
    let mut cfg = ClientConfig::new(client);
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, h)
}

#[test]
fn background_off_target_window_refusals_get_distinct_local_hints() {
    let (mut c, mut brain, h) = off_target_session("freefall-windows/0.1", Mode::Background, "off_target_window");
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            bg("p1", "click 10 20"),
            bg("ok", "move 30 40"),
            bg("k1", r#"type "search words""#),
            bg("k2", "press return"),
            bg("p2", "scroll 20 30 0 1"),
        ]),
    );
    assert_eq!(r.len(), 5);
    for (res, id) in r.iter().zip(["p1", "ok", "k1", "k2", "p2"]) {
        assert_eq!(res["cmd_id"], id);
        assert_eq!(res["ok"], id == "ok");
        if id == "ok" {
            assert_eq!(res["observed"]["via"], "pid-events");
        } else {
            assert_eq!(res["error"], "off_target_window");
            assert!(res.get("observed").is_none());
        }
    }
    let pointer = "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
    let keyboard = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";
    assert_eq!(
        c.refusal_hints().collect::<Vec<_>>(),
        [
            format!("p1: {pointer}"),
            format!("k1: {keyboard}"),
            format!("k2: {keyboard}"),
            format!("p2: {pointer}")
        ]
    );
    assert!(c.log.iter().all(|l| l.starts_with("step ")) && c.said.is_empty(), "{:?}", c.log);
    assert_eq!(h.posted.borrow().len(), 1);
    assert_eq!(h.released.borrow().len(), 4);
}

#[test]
fn off_target_window_hints_stay_gated_to_exact_windows_background_post_failures() {
    let windows = "freefall-windows/0.1";
    for (client, mode, error) in [
        ("freefall-linux/0.1", Mode::Background, "off_target_window"),
        (windows, Mode::Drive, "off_target_window"),
        (
            windows,
            Mode::Background,
            "off_target_window: the target app is not in front",
        ),
        (windows, Mode::Background, "input: blocked part way (fake)"),
    ] {
        let (mut c, mut brain, _) = off_target_session(client, mode, error);
        let r = command(
            &mut brain,
            &mut c,
            json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1}]),
        );
        assert_eq!(r[0]["error"], error);
        assert!(c.refusal_hints().next().is_none());
    }

    let (mut c, mut brain, _) = off_target_session(windows, Mode::Background, "off_target_window");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 99},
            {"cmd_id": "c2", "line": "press #1", "frame_seq": 1, "element": {"table": "t9", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["error"], "no_frame_mapping");
    assert_eq!(r[1]["error"], "stale_target");
    assert!(c.refusal_hints().next().is_none());

    c.cfg.scope = CaptureScope::FullScreen { display: 1 };
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c3", "line": "press return", "frame_seq": 1}]),
    );
    assert_eq!(r[0]["error"], "no_target_app");
    assert!(c.refusal_hints().next().is_none());
}

/// Echo: Drive while the user keeps using the PC (`ClientConfig::own_cursor`).
fn shared_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (mut c, mut brain, h) = drive_session();
    c.cfg.own_cursor = true;
    *h.pointer.borrow_mut() = Some((900.0, 700.0));
    c.capture_once().unwrap();
    while !brain.idle() {}
    (c, brain, h)
}

fn user(kind: UserEventKind) -> UserEvent {
    UserEvent {
        kind,
        tag: 0,
        t: freefall_client_core::safety::clock(),
    }
}

/// `cmd`, planned on the newest frame.
fn on_new_frame(c: &mut Client<MemTransport>, brain: &mut Brain, id: &str, line: &str) -> Value {
    c.capture_once().unwrap();
    let mut seq = 0;
    while let Some(Incoming::Text(t)) = brain.0.recv(Duration::from_millis(20)).unwrap().or(None).map(|m| match m {
        Incoming::Binary(_) => Incoming::Text("{}".into()),
        m => m,
    }) {
        let v: Value = serde_json::from_str(&t).unwrap();
        if v["type"] == "media.frame.meta" {
            seq = v["data"]["seq"].as_u64().unwrap();
        }
    }
    json!({"cmd_id": id, "line": line, "frame_seq": seq, "mode": "drive"})
}

fn finish(c: &mut Client<MemTransport>, n: usize) {
    let until = Instant::now() + Duration::from_secs(5);
    while c.results.len() < n {
        assert!(Instant::now() < until, "still waiting: {:?}", c.results);
        c.pump(Duration::from_millis(20)).unwrap();
    }
}

#[test]
fn a_click_gives_the_pointer_back_where_the_user_had_it() {
    let (mut c, mut brain, h) = shared_session();
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    let r = command(&mut brain, &mut c, json!([click]));
    assert_eq!(r[0]["ok"], json!(true));
    let at = h.posted.borrow()[0].1.to_string();
    assert_eq!(
        h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect::<Vec<_>>(),
        [&at[..], "sleep 40", &at[..], "mouse_down left", "sleep 80", &at[..], "mouse_up left"],
        "every press goes out together with a move to its place"
    );
    assert_eq!(*h.pointer.borrow(), Some((900.0, 700.0)));
    // The user's hand moved on meanwhile: so does the place it goes back to.
    *h.nudge.borrow_mut() = (30.0, -10.0);
    let click = on_new_frame(&mut c, &mut brain, "c2", "click 100 100");
    command(&mut brain, &mut c, json!([click]));
    assert_eq!(*h.pointer.borrow(), Some((930.0, 690.0)));
}

#[test]
fn a_blocked_click_gives_the_pointer_back_too() {
    let (mut c, mut brain, h) = shared_session();
    *h.fail_after.borrow_mut() = Some(2);
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    let r = command(&mut brain, &mut c, json!([click]));
    assert_eq!(r[0]["ok"], json!(false));
    assert_eq!(*h.pointer.borrow(), Some((900.0, 700.0)));
}

#[test]
fn a_hover_keeps_the_pointer_until_the_next_click_or_the_end() {
    let (mut c, mut brain, h) = shared_session();
    let hover = on_new_frame(&mut c, &mut brain, "c1", "move 100 100");
    command(&mut brain, &mut c, json!([hover]));
    assert_eq!(*h.pointer.borrow(), Some((100.5, 100.5)));
    let click = on_new_frame(&mut c, &mut brain, "c2", "click 200 200");
    command(&mut brain, &mut c, json!([click]));
    assert_eq!(*h.pointer.borrow(), Some((900.0, 700.0)), "back past the hover");
    // The task ends on a hover.
    let hover = on_new_frame(&mut c, &mut brain, "c3", "move 100 100");
    command(&mut brain, &mut c, json!([hover]));
    brain.say("task.updated", json!({"task_id": 1, "title": "t", "state": "done"}));
    c.pump(T).unwrap();
    assert_eq!(*h.pointer.borrow(), Some((900.0, 700.0)));
}

#[test]
fn a_hover_the_user_moved_away_from_is_theirs() {
    let (mut c, mut brain, h) = shared_session();
    let hover = on_new_frame(&mut c, &mut brain, "c1", "move 100 100");
    command(&mut brain, &mut c, json!([hover]));
    *h.pointer.borrow_mut() = Some((400.0, 300.0));
    c.on_user_event(user(UserEventKind::MouseMove)).unwrap();
    let click = on_new_frame(&mut c, &mut brain, "c2", "click 200 200");
    command(&mut brain, &mut c, json!([click]));
    assert_eq!(*h.pointer.borrow(), Some((400.0, 300.0)));
}

#[test]
fn a_held_button_keeps_the_pointer_until_it_is_released() {
    let (mut c, mut brain, h) = shared_session();
    for (id, line) in [("c1", "move 100 100"), ("c2", "hold mouse left"), ("c3", "move 300 300")] {
        let l = on_new_frame(&mut c, &mut brain, id, line);
        assert_eq!(command(&mut brain, &mut c, json!([l]))[0]["ok"], json!(true), "{line}");
    }
    assert_eq!(*h.pointer.borrow(), Some((300.5, 300.5)));
    let l = on_new_frame(&mut c, &mut brain, "c4", "release mouse left");
    command(&mut brain, &mut c, json!([l]));
    assert_eq!(*h.pointer.borrow(), Some((900.0, 700.0)));
}

#[test]
fn a_drop_lands_on_its_spot_whatever_the_users_hand_does() {
    let (mut c, mut brain, h) = shared_session();
    let drag = on_new_frame(&mut c, &mut brain, "c1", "drag 100 100 300 300");
    command(&mut brain, &mut c, json!([drag]));
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(posted[posted.len() - 2..], ["mouse_move 300.5 300.5", "mouse_up left"]);
}

#[test]
fn touching_the_mouse_or_keyboard_never_pauses_but_esc_twice_stops() {
    let (mut c, mut brain, h) = shared_session();
    brain.say("computer.label.updated", json!({"label": "Working"}));
    c.pump(T).unwrap();
    for _ in 0..50 {
        assert_eq!(c.on_user_event(user(UserEventKind::MouseMove)).unwrap(), Decision::Ignore);
    }
    for kind in [
        UserEventKind::MouseDown,
        UserEventKind::MouseUp,
        UserEventKind::Scroll,
        UserEventKind::KeyDown { escape: false },
        UserEventKind::KeyUp,
        UserEventKind::KeyDown { escape: true },
    ] {
        assert_eq!(c.on_user_event(user(kind)).unwrap(), Decision::Ignore, "{kind:?}");
    }
    assert!(brain.idle(), "the brain hears nothing of it");
    // The same Esc a second time.
    assert_eq!(
        c.on_user_event(user(UserEventKind::KeyDown { escape: true })).unwrap(),
        Decision::KillAll
    );
    assert_eq!(brain.expect("computer.input.nack")["scope"], "escape");
    assert!(c.stopped());
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn a_moving_mouse_does_not_hold_a_click_up() {
    let (mut c, mut brain, h) = shared_session();
    c.set_user_monitor(Box::new(|| vec![user(UserEventKind::MouseMove)]));
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    command(&mut brain, &mut c, json!([click]));
    let at = h.posted.borrow()[0].1.to_string();
    assert_eq!(
        h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect::<Vec<_>>(),
        [&at[..], "sleep 40", &at[..], "mouse_down left", "mouse_up left"],
        "no pause with the button down: the user's moves would make it a drag"
    );
}

#[test]
fn a_click_waits_for_the_users_drag_to_end() {
    let (mut c, mut brain, h) = shared_session();
    *h.user_busy.borrow_mut() = true;
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    brain.say("computer.commands", json!({"cmds": [click]}));
    for _ in 0..5 {
        c.pump(Duration::from_millis(20)).unwrap();
    }
    assert!(h.posted.borrow().is_empty() && c.results.is_empty());
    *h.user_busy.borrow_mut() = false;
    finish(&mut c, 1);
    assert!(c.results[0].ok);
    assert_eq!(h.posted.borrow().len(), 7);
}

#[test]
fn a_click_waits_only_briefly_after_the_users_own_click() {
    let (mut c, mut brain, _h) = shared_session();
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    c.on_user_event(user(UserEventKind::MouseUp)).unwrap();
    let clicked = Instant::now();
    brain.say("computer.commands", json!({"cmds": [click]}));
    finish(&mut c, 1);
    let took = clicked.elapsed();
    assert!(took >= Duration::from_millis(300) && took < Duration::from_millis(1500), "{took:?}");
}

#[test]
fn a_click_waits_until_two_seconds_after_the_users_typing_and_esc_twice_ends_the_wait() {
    let (mut c, mut brain, h) = shared_session();
    let click = on_new_frame(&mut c, &mut brain, "c1", "click 100 100");
    c.on_user_event(user(UserEventKind::KeyDown { escape: false })).unwrap();
    let typed = Instant::now();
    brain.say("computer.commands", json!({"cmds": [click]}));
    finish(&mut c, 1);
    assert!(typed.elapsed() >= Duration::from_millis(1950), "{:?}", typed.elapsed());
    assert_eq!(h.posted.borrow().len(), 7);

    *h.user_busy.borrow_mut() = true;
    let click = on_new_frame(&mut c, &mut brain, "c2", "click 100 100");
    brain.say("computer.commands", json!({"cmds": [click]}));
    c.pump(T).unwrap();
    for _ in 0..2 {
        c.on_user_event(user(UserEventKind::KeyDown { escape: true })).unwrap();
    }
    assert!(c.stopped());
    assert!(!c.results[1].ok);
    assert_eq!(h.posted.borrow().len(), 7, "the waiting click never went out");
}

#[test]
fn keys_planned_before_the_user_clicked_elsewhere_are_planned_again() {
    let (mut c, mut brain, h) = shared_session();
    let old = on_new_frame(&mut c, &mut brain, "c1", "type \"hello\"");
    c.on_user_event(user(UserEventKind::MouseDown)).unwrap();
    brain.say("computer.commands", json!({"cmds": [old]}));
    finish(&mut c, 1);
    assert_eq!(c.results[0].error.as_deref(), Some("stale_target"));
    assert!(h.posted.borrow().is_empty());
    // Planned on a picture taken after it: typed.
    let new = on_new_frame(&mut c, &mut brain, "c2", "type \"hello\"");
    brain.say("computer.commands", json!({"cmds": [new]}));
    finish(&mut c, 2);
    assert!(c.results[1].ok);
    // Echo's own click in the same batch sets the focus again.
    let click = on_new_frame(&mut c, &mut brain, "c3", "click 100 100");
    let mut text = click.clone();
    text["cmd_id"] = json!("c4");
    text["line"] = json!("type \"hello\"");
    c.on_user_event(user(UserEventKind::MouseDown)).unwrap();
    brain.say("computer.commands", json!({"cmds": [click, text]}));
    finish(&mut c, 4);
    assert!(c.results[3].ok);
}

/// The texts typed so far.
fn typed(h: &FakeHandles) -> Vec<String> {
    let posted = h.posted.borrow();
    let text = |e: &PlannedEvent| match e {
        PlannedEvent::Unicode { text } => Some(text.clone()),
        _ => None,
    };
    posted.iter().filter_map(|(_, e)| text(e)).collect()
}

/// `type "while dragging"`, cut short after two characters by a mouse press.
fn cut_typing(c: &mut Client<MemTransport>, brain: &mut Brain, h: &FakeHandles) {
    *h.touch.borrow_mut() = Some(f64::NEG_INFINITY);
    *h.place.borrow_mut() = (1, 2);
    *h.cut_after.borrow_mut() = Some((2, "interrupted: user input while typing"));
    let line = on_new_frame(c, brain, "c1", "type \"while dragging\"");
    brain.say("computer.commands", json!({"cmds": [line]}));
    c.pump(T).unwrap();
    assert_eq!(typed(h), ["wh"]);
    assert!(c.results.is_empty(), "the line is not over");
    assert!(c.log.iter().any(|l| l.starts_with("typing cut short after 2 of 14 characters: interrupted")));
}

#[test]
fn a_line_cut_short_by_the_mouse_goes_on_after_the_drag() {
    let (mut c, mut brain, h) = shared_session();
    cut_typing(&mut c, &mut brain, &h);
    c.on_user_event(user(UserEventKind::MouseDown)).unwrap();
    *h.user_busy.borrow_mut() = true;
    for _ in 0..5 {
        c.pump(Duration::from_millis(20)).unwrap();
    }
    assert_eq!(typed(&h), ["wh"], "not during the drag");
    *h.user_busy.borrow_mut() = false;
    // Cut once more, then finished.
    *h.cut_after.borrow_mut() = Some((3, "interrupted: user input while typing"));
    finish(&mut c, 1);
    assert!(c.results[0].ok, "{:?}", c.results);
    assert_eq!(typed(&h), ["wh", "ile", " dragging"]);
    assert!(!c.log.iter().any(|l| l.contains("dragging")), "no text in the log");
}

#[test]
fn a_line_cut_short_never_goes_on_where_the_user_clicked() {
    let (mut c, mut brain, h) = shared_session();
    cut_typing(&mut c, &mut brain, &h);
    *h.place.borrow_mut() = (3, 4); // another window came to the front
    finish(&mut c, 1);
    let why = "stale_target: typed 2 of 14 characters, then another window or field got the keyboard";
    assert_eq!(c.results[0].error.as_deref(), Some(why));
    assert_eq!(typed(&h), ["wh"]);

    // The same window, but the press was in its text.
    let (mut c, mut brain, h) = shared_session();
    cut_typing(&mut c, &mut brain, &h);
    *h.touch.borrow_mut() = Some(freefall_client_core::safety::clock());
    finish(&mut c, 1);
    let why = "stale_target: typed 2 of 14 characters, then the user clicked or typed in that window";
    assert_eq!(c.results[0].error.as_deref(), Some(why));
    assert_eq!(typed(&h), ["wh"]);
}

#[test]
fn esc_twice_ends_a_line_cut_short() {
    let (mut c, mut brain, h) = shared_session();
    cut_typing(&mut c, &mut brain, &h);
    for _ in 0..2 {
        c.on_user_event(user(UserEventKind::KeyDown { escape: true })).unwrap();
    }
    assert!(c.stopped());
    for _ in 0..5 {
        c.pump(Duration::from_millis(20)).ok();
    }
    assert_eq!(typed(&h), ["wh"]);
}

#[test]
fn a_press_in_another_window_does_not_make_typing_stale_when_the_window_is_the_same() {
    let (mut c, mut brain, h) = shared_session();
    *h.touch.borrow_mut() = Some(f64::NEG_INFINITY);
    let line = on_new_frame(&mut c, &mut brain, "c1", "type \"hello\"");
    c.on_user_event(user(UserEventKind::MouseDown)).unwrap();
    // No window came with the line: it cannot be checked, so any press counts.
    brain.say("computer.commands", json!({"cmds": [line]}));
    finish(&mut c, 1);
    assert_eq!(c.results[0].error.as_deref(), Some("stale_target"));
    assert!(typed(&h).is_empty());

    *h.stamp.borrow_mut() = Some("notepad".into());
    let mut line = on_new_frame(&mut c, &mut brain, "c2", "type \"hello\"");
    line["window"] = json!("notepad");
    c.on_user_event(user(UserEventKind::MouseDown)).unwrap();
    brain.say("computer.commands", json!({"cmds": [line.clone()]}));
    finish(&mut c, 2);
    assert!(c.results[1].ok, "{:?}", c.results);
    assert_eq!(typed(&h), ["hello"]);
    // The press was in that window.
    *h.touch.borrow_mut() = Some(freefall_client_core::safety::clock());
    line["cmd_id"] = json!("c3");
    brain.say("computer.commands", json!({"cmds": [line]}));
    finish(&mut c, 3);
    assert_eq!(c.results[2].error.as_deref(), Some("stale_target"));
}
fn login_tree() -> Vec<AxNode> {
    let field = |title: &str, rect| AxNode {
        role: "field".into(),
        title: Some(title.into()),
        enabled: true,
        owner: Some(APP),
        rect,
        ..Default::default()
    };
    let mut password = field("Password", [100, 200, 200, 30]);
    password.secure = true;
    password.value = Some("hunter2".into());
    vec![
        field("User", [100, 100, 200, 30]),
        password,
        button("Sign in", [100, 300, 80, 30], true),
    ]
}

#[test]
fn a_password_field_is_listed_by_role_and_frame_and_never_typed_into_without_a_yes() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend(login_tree());
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(
        table["elements"][1],
        json!({"n": 2, "role": "password", "x": 100, "y": 200, "w": 200, "h": 30}),
        "role and frame only"
    );
    assert!(!table.to_string().contains("hunter2") && !table.to_string().contains("Password"));

    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let yes = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background", "confirmed": true});
    let el = |n| json!({"table": "t1", "n": n});
    let posted = |h: &FakeHandles| h.posted.borrow().len();

    // Click into the password field, then type: refused until the yes.
    let r = command(&mut brain, &mut c, json!([bg("c1", "click 150 215")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    let before = posted(&h);
    let r = command(&mut brain, &mut c, json!([bg("c2", "type \"hunter2\"")]));
    assert_eq!(
        (r[0]["ok"].clone(), r[0]["error"].clone()),
        (json!(false), json!("secure_field"))
    );
    assert_eq!(posted(&h), before, "nothing typed");
    let r = command(
        &mut brain,
        &mut c,
        // Return in the password field submits it: it needs its own yes.
        json!([yes("c3", "type \"hunter2\""), yes("c4", "press return")]),
    );
    assert_eq!(
        (r[0]["ok"].clone(), r[1]["ok"].clone()),
        (json!(true), json!(true)),
        "{r:?}"
    );
    assert!(posted(&h) > before, "typed after the yes");

    // A click into the user field: typing there runs unasked.
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c5", "click 150 115"), bg("c6", "type \"ada\"")]),
    );
    assert_eq!(
        (r[0]["ok"].clone(), r[1]["ok"].clone()),
        (json!(true), json!(true)),
        "{r:?}"
    );

    // Any element line on the password row, with or without the yes, is
    // refused first in Background: it would focus the field and steal the
    // foreground. So the brain never asks for a line that cannot run, and
    // the hint says how: click it, then type.
    let before = posted(&h);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c7", "line": "type #2 \"x\"", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c8", "line": "type #2 \"x\"", "frame_seq": 1, "mode": "background", "element": el(2), "confirmed": true},
            {"cmd_id": "c9", "line": "press #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c9b", "line": "focus #2", "frame_seq": 1, "mode": "background", "element": el(2)},
        ]),
    );
    for res in &r {
        assert_eq!(res["error"], json!(privacy::SECURE_BACKGROUND_FOCUS), "{r:?}");
    }
    assert!(privacy::SECURE_BACKGROUND_FOCUS.ends_with("click it, then type"));
    assert_eq!(posted(&h), before, "nothing typed");
    assert!(h.acted.borrow().is_empty(), "not focused");

    // A click into the user field: typing runs unasked.
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c10", "click 150 115"), bg("c11", "type \"y\"")]),
    );
    assert_eq!(
        (r[0]["ok"].clone(), r[1]["ok"].clone()),
        (json!(true), json!(true)),
        "{r:?}"
    );

    // The OS reports the password field focused (Tab, autofocus): refused.
    h.tree.borrow_mut()[1].focused = true;
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c12", "type \"y\""), yes("c13", "type \"y\"")]),
    );
    assert_eq!(r[0]["error"], json!("secure_field"));
    assert_eq!(r[1]["ok"], json!(true));
}

fn login_session(mode: Mode) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (mut c, mut brain, h) = session(mode, true);
    h.tree.borrow_mut().extend(login_tree());
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.expect("ax.elements");
    (c, brain, h)
}

#[test]
fn a_confirmed_type_into_a_password_row_focuses_it_and_types_keys_in_drive() {
    let (mut c, mut brain, h) = login_session(Mode::Drive);
    c.cfg.drive_consent = true;
    let drive = |id: &str, line: &str, confirmed: bool| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive", "element": {"table": "t1", "n": 2}, "confirmed": confirmed});
    let before = h.posted.borrow().len();
    let r = command(&mut brain, &mut c, json!([drive("d1", "type #2 \"x\"", false)]));
    assert_eq!(r[0]["error"], json!("secure_field"), "{r:?}");
    assert!(h.acted.borrow().is_empty(), "not even focused");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            drive("d2", "type #2 \"x\"", true),
            {"cmd_id": "d3", "line": "type \"more\"", "frame_seq": 1, "mode": "drive"},
        ]),
    );
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert_eq!(
        *h.acted.borrow(),
        vec![(String::new(), AxAction::Focus)],
        "focused by role and frame only, never an AX value"
    );
    assert!(h.posted.borrow().len() > before, "typed as keys");
    assert_eq!(r[1]["error"], json!("secure_field"), "focus is there now");
}

fn bg(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"})
}

fn yes(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background", "confirmed": true})
}

/// Found in review: Return and Space into a focused password field were
/// posted without a yes.
#[test]
fn return_or_space_into_a_password_field_needs_a_yes() {
    let (mut c, mut brain, h) = login_session(Mode::Background);
    h.tree.borrow_mut()[1].focused = true;
    let before = h.posted.borrow().len();
    let lines = [
        "press return",
        "press enter",
        "press space",
        "press shift+return",
        "press cmd+return",
        "hold return",
        "hold space",
    ];
    for (i, line) in lines.iter().enumerate() {
        let r = command(&mut brain, &mut c, json!([bg(&format!("c{i}"), line)]));
        assert_eq!(r[0]["error"], json!("secure_field"), "{line}: {r:?}");
    }
    assert_eq!(h.posted.borrow().len(), before, "nothing posted");
    let r = command(&mut brain, &mut c, json!([yes("y1", "press return")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    // Other keys are not refused for the field: Tab moves on, Cmd+Space is a shortcut.
    for (i, line) in ["press tab", "press cmd+space", "press escape"].iter().enumerate() {
        let r = command(&mut brain, &mut c, json!([bg(&format!("o{i}"), line)]));
        assert_eq!(r[0]["ok"], json!(true), "{line}: {r:?}");
    }
}

/// Found in review: a focus read that fails (a timeout, a dead bus) counted as "not a
/// password field", so the keys went out. It counts as one now.
#[test]
fn a_focus_read_that_fails_counts_as_a_password_field() {
    let (mut c, mut brain, h) = login_session(Mode::Background);
    *h.ax_fail.borrow_mut() = Some("probe: AX read timed out".into());
    let before = h.posted.borrow().len();
    for (i, line) in ["type \"hunter2\"", "press return", "press space"].iter().enumerate() {
        let r = command(&mut brain, &mut c, json!([bg(&format!("c{i}"), line)]));
        assert_eq!(r[0]["error"], json!("secure_field"), "{line}: {r:?}");
    }
    assert_eq!(h.posted.borrow().len(), before, "nothing posted");
    let r = command(&mut brain, &mut c, json!([yes("y1", "type \"hunter2\"")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert!(h.posted.borrow().len() > before);
}

/// Found in review: the client reads focus once, before it types, so a Tab inside the
/// line moves into a field it never checked (the password field). Such a
/// line needs a yes; Tab at the end, with nothing after it, does not.
#[test]
fn a_tab_then_more_text_in_one_line_needs_a_yes() {
    let (mut c, mut brain, h) = login_session(Mode::Background);
    let r = command(&mut brain, &mut c, json!([bg("c1", "click 150 115")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    let before = h.posted.borrow().len();
    for (i, line) in [
        "type \"ada\\thunter2\"",
        "type \"ada\\thunter2\\n\"",
        "type \"ada\\t \"",
    ]
    .iter()
    .enumerate()
    {
        let r = command(&mut brain, &mut c, json!([bg(&format!("t{i}"), line)]));
        assert_eq!(r[0]["error"], json!("secure_field"), "{line}: {r:?}");
    }
    assert_eq!(h.posted.borrow().len(), before, "nothing typed");
    let r = command(&mut brain, &mut c, json!([yes("y1", "type \"ada\\thunter2\"")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c2", "click 150 115"), bg("c3", "type \"ada\\t\"")]),
    );
    assert_eq!(
        (r[0]["ok"].clone(), r[1]["ok"].clone()),
        (json!(true), json!(true)),
        "{r:?}"
    );
}

#[test]
fn dry_run_types_nothing_so_it_is_never_refused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    h.tree.borrow_mut().extend(login_tree());
    h.tree.borrow_mut()[1].focused = true;
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.expect("ax.elements");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "type \"x\"", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn drive_types_into_a_focused_password_field_only_with_the_users_yes() {
    let (mut c, mut brain, h) = shared_session();
    *h.front.borrow_mut() = Some(APP);
    let secure = freefall_client_core::backend::FocusInfo {
        role: privacy::SECURE_ROLE.into(),
        ..Default::default()
    };
    *h.focus.borrow_mut() = Some(secure);
    for (id, line) in [("c1", "type \"hunter2\""), ("c2", "press return")] {
        let l = on_new_frame(&mut c, &mut brain, id, line);
        assert_eq!(command(&mut brain, &mut c, json!([l]))[0]["error"], privacy::SECURE_FIELD, "{line}");
    }
    assert!(h.posted.borrow().is_empty());
    let mut yes = on_new_frame(&mut c, &mut brain, "c3", "type \"hunter2\"");
    yes["confirmed"] = json!(true);
    assert_eq!(command(&mut brain, &mut c, json!([yes]))[0]["ok"], json!(true));
    // One yes per sign-in: the Return right after it sends it, a second one asks.
    let l = on_new_frame(&mut c, &mut brain, "c5", "press return");
    assert_eq!(command(&mut brain, &mut c, json!([l]))[0]["ok"], json!(true));
    let l = on_new_frame(&mut c, &mut brain, "c6", "press return");
    assert_eq!(command(&mut brain, &mut c, json!([l]))[0]["error"], privacy::SECURE_FIELD);
    // Another field has the keyboard now.
    *h.focus.borrow_mut() = None;
    let l = on_new_frame(&mut c, &mut brain, "c4", "type \"a\\tb\"");
    assert_eq!(command(&mut brain, &mut c, json!([l]))[0]["ok"], json!(true));
}

// ------------------------------- Eve's branch: a PC shared with its user
const MINE: &str = "1:10:5:[0, 0, 9, 9]";
const THEIRS: &str = "2:20:5:[0, 0, 9, 9]";

/// A session whose work is in `MINE`.
fn beside_the_user() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (mut c, mut brain, h) = shared_session();
    *h.stamp.borrow_mut() = Some(MINE.into());
    *h.touch.borrow_mut() = Some(f64::NEG_INFINITY);
    let r = front(&mut c, &mut brain, json!({"op": "look", "fresh": true}));
    assert_eq!((&r["ok"], &r["moved"]), (&json!(true), &json!(false)));
    (c, brain, h)
}

fn front(c: &mut Client<MemTransport>, brain: &mut Brain, mut q: Value) -> Value {
    q["query_id"] = json!("front_1");
    brain.say("window.front", q);
    c.pump(T).unwrap();
    answer(brain, "window.front.result")
}

fn answer(brain: &mut Brain, kind: &str) -> Value {
    loop {
        let (k, d) = brain.next();
        if k == kind {
            return d;
        }
    }
}

fn now() -> f64 {
    freefall_client_core::safety::clock()
}

fn key(t: f64) -> UserEvent {
    UserEvent { t, ..user(UserEventKind::KeyDown { escape: false }) }
}

const BOX: &str = "9:90:5:[0, 0, 9, 9]";

fn window(stamp: &str, app: &str, ours: bool) -> freefall_client_core::backend::OpenWindow {
    freefall_client_core::backend::OpenWindow { stamp: stamp.into(), app: app.into(), title: "t".into(), ours, ..Default::default() }
}

#[test]
fn a_request_typed_in_echos_box_starts_in_the_window_below_it() {
    let (mut c, mut brain, h) = shared_session();
    *h.stamp.borrow_mut() = Some(BOX.into());
    *h.touch.borrow_mut() = Some(f64::NEG_INFINITY);
    let hidden = freefall_client_core::backend::OpenWindow { minimized: true, ..window(THEIRS, "mail", false) };
    *h.open.borrow_mut() = vec![window(BOX, "echo", true), hidden, window(MINE, "notepad", false)];
    c.on_user_event(key(now())).unwrap(); // Enter in the box
    c.live_text("write hello").unwrap();
    let r = front(&mut c, &mut brain, json!({"op": "look", "fresh": true, "wait_s": 5}));
    assert_eq!((&r["ok"], &r["moved"]), (&json!(true), &json!(true)), "at once");
    assert_eq!(*h.brought.borrow(), [MINE]);
    let open = r["open"].as_array().unwrap();
    assert_eq!(open.len(), 2, "the box is not among them");
    assert_eq!((&open[0]["minimized"], &open[1]["covered"]), (&json!(true), &json!(false)));
    assert_eq!((&open[1]["app"], &open[1]["front"]), (&json!("notepad"), &json!(true)));
    // The box is no window to go back to.
    front(&mut c, &mut brain, json!({"op": "give"}));
    assert_eq!(h.brought.borrow().len(), 1);
}

#[test]
fn a_window_under_another_is_listed_as_covered() {
    let (mut c, mut brain, h) = beside_the_user();
    let at = |stamp: &str, rect| freefall_client_core::backend::OpenWindow { rect, ..window(stamp, "a", false) };
    *h.open.borrow_mut() = vec![
        at("1:1:1:", [0.0, 0.0, 100.0, 100.0]),
        at("2:1:1:", [0.0, 0.0, 100.0, 120.0]),
        at("3:1:1:", [0.0, 0.0, 100.0, 300.0]),
        at("4:1:1:", [2000.0, 0.0, 100.0, 100.0]),
    ];
    let r = front(&mut c, &mut brain, json!({"op": "look"}));
    let covered: Vec<_> = r["open"].as_array().unwrap().iter().map(|w| w["covered"].as_bool().unwrap()).collect();
    assert_eq!(covered, [false, true, false, false]);
}

#[test]
fn a_user_who_types_the_next_request_keeps_the_box() {
    let (mut c, mut brain, h) = shared_session();
    *h.stamp.borrow_mut() = Some(BOX.into());
    *h.open.borrow_mut() = vec![window(BOX, "echo", true), window(MINE, "notepad", false)];
    c.live_text("write hello").unwrap();
    c.on_user_event(key(now())).unwrap();
    let r = front(&mut c, &mut brain, json!({"op": "look", "fresh": true, "wait_s": 0}));
    assert_eq!((&r["ok"], &r["why"]), (&json!(false), &json!("busy")));
    assert!(h.brought.borrow().is_empty());
}

#[test]
fn a_window_the_brain_picks_from_the_list_becomes_echos() {
    let (mut c, mut brain, h) = beside_the_user();
    *h.open.borrow_mut() = vec![window(MINE, "calc", false), window(THEIRS, "notepad", false), window(BOX, "echo", true)];
    for other in ["5:5:5:[]", BOX] {
        let r = front(&mut c, &mut brain, json!({"op": "show", "window": other}));
        assert_eq!((&r["ok"], &r["why"]), (&json!(false), &json!("gone")), "{other}");
    }
    let r = front(&mut c, &mut brain, json!({"op": "show", "window": THEIRS}));
    assert_eq!((&r["ok"], &r["moved"]), (&json!(true), &json!(true)));
    let r = front(&mut c, &mut brain, json!({"op": "act"}));
    assert_eq!((&r["ok"], &r["moved"]), (&json!(true), &json!(false)));
    assert_eq!(*h.brought.borrow(), [THEIRS]);
}

#[test]
fn the_brain_hears_which_program_is_in_front_before_it_types() {
    let (mut c, mut brain, h) = shared_session();
    *h.front.borrow_mut() = Some(APP);
    *h.touch.borrow_mut() = Some(f64::NEG_INFINITY);
    *h.stamp.borrow_mut() = Some(MINE.into()); // the box gave the keyboard back by itself, and nothing told the brain
    brain.say("window.front", json!({"query_id": "front_1", "op": "look", "fresh": true}));
    c.pump(T).unwrap();
    let kinds: Vec<String> = std::iter::from_fn(|| Some(brain.next().0)).take_while(|k| k != "window.front.result").collect();
    assert!(kinds.iter().any(|k| k == "client.state"), "{kinds:?}");
}

#[test]
fn nothing_is_typed_or_clicked_in_a_window_the_user_switched_to() {
    for line in [r#"type "33""#, "press enter", "click 100 100"] {
        let (mut c, mut brain, h) = beside_the_user();
        c.on_user_event(key(now())).unwrap();
        *h.stamp.borrow_mut() = Some(THEIRS.into());
        c.pump(Duration::from_millis(5)).unwrap();
        std::thread::sleep(Duration::from_millis(2100)); // the user rests: only the window is wrong
        brain.say("computer.commands", json!({"cmds": [cmd("c1", line)]}));
        for _ in 0..40 {
            c.pump(Duration::from_millis(20)).unwrap();
        }
        let r = answer(&mut brain, "computer.command.results");
        assert_eq!(r["results"][0]["error"], "stale_target", "{line}");
        assert!(h.posted.borrow().is_empty(), "{line}");
    }
}

#[test]
fn echos_window_comes_in_a_pause_and_the_users_comes_back() {
    let (mut c, mut brain, h) = beside_the_user();
    c.on_user_event(key(now())).unwrap();
    *h.stamp.borrow_mut() = Some(THEIRS.into());
    brain.say("window.front", json!({"query_id": "front_2", "op": "act", "wait_s": 30}));
    c.pump(T).unwrap();
    c.pump(Duration::from_millis(5)).unwrap();
    assert!(h.brought.borrow().is_empty(), "the user types right now");
    let since = std::time::Instant::now();
    while h.brought.borrow().is_empty() && since.elapsed().as_secs() < 5 {
        c.pump(Duration::from_millis(20)).unwrap();
    }
    let r = answer(&mut brain, "window.front.result");
    assert_eq!((&r["ok"], &r["moved"], &r["touched"]), (&json!(true), &json!(true), &json!(false)));
    assert!(r["waited_ms"].as_u64().unwrap() > 1500);
    let r = front(&mut c, &mut brain, json!({"op": "give"}));
    assert_eq!(r["ok"], true);
    assert_eq!(*h.brought.borrow(), [MINE, THEIRS]);
    // Nothing to give back twice.
    front(&mut c, &mut brain, json!({"op": "give"}));
    assert_eq!(h.brought.borrow().len(), 2);
}

#[test]
fn a_key_while_echos_window_is_there_gives_the_users_back_at_once() {
    let (mut c, mut brain, h) = beside_the_user();
    c.on_user_event(key(now())).unwrap();
    *h.stamp.borrow_mut() = Some(THEIRS.into());
    c.pump(Duration::from_millis(5)).unwrap();
    std::thread::sleep(Duration::from_millis(2100));
    assert_eq!(front(&mut c, &mut brain, json!({"op": "act", "wait_s": 5}))["moved"], true);
    let now = now();
    *h.touch.borrow_mut() = Some(now);
    c.on_user_event(key(now)).unwrap();
    c.pump(Duration::from_millis(5)).unwrap();
    assert_eq!(*h.brought.borrow(), [MINE, THEIRS]);
    std::thread::sleep(Duration::from_millis(2100));
    // That key may have landed in Echo's window: it is told to look again.
    assert_eq!(front(&mut c, &mut brain, json!({"op": "act", "wait_s": 5}))["touched"], true);
}

#[test]
fn a_window_that_is_gone_or_a_user_without_a_pause_is_said() {
    let (mut c, mut brain, h) = beside_the_user();
    c.on_user_event(key(now())).unwrap();
    *h.stamp.borrow_mut() = Some(THEIRS.into());
    let r = front(&mut c, &mut brain, json!({"op": "act", "wait_s": 0}));
    assert_eq!((&r["ok"], &r["why"]), (&json!(false), &json!("busy")));
    *h.windows_stay.borrow_mut() = true;
    std::thread::sleep(Duration::from_millis(2100));
    let r = front(&mut c, &mut brain, json!({"op": "act", "wait_s": 0}));
    assert_eq!((&r["ok"], &r["why"]), (&json!(false), &json!("gone")));
}

#[test]
fn a_dialog_of_the_program_is_still_echos_window() {
    let (mut c, mut brain, h) = beside_the_user();
    *h.stamp.borrow_mut() = Some("3:10:5:[2, 2, 5, 5]".into()); // nobody pressed anything
    let r = front(&mut c, &mut brain, json!({"op": "act"}));
    assert_eq!((&r["ok"], &r["moved"]), (&json!(true), &json!(false)));
    assert!(h.brought.borrow().is_empty());
}

/// `line` runs and is cut short after `n` characters because the user went to their own window.
fn leaves_while_echo_types(c: &mut Client<MemTransport>, brain: &mut Brain, h: &FakeHandles, line: Value, n: usize) {
    h.front.borrow_mut().replace(TargetBinding { pid: 10, start_time: 5 });
    *h.field.borrow_mut() = Some(String::new());
    *h.place.borrow_mut() = (1, 2);
    *h.cut_after.borrow_mut() = Some((n, "interrupted: user input while typing"));
    brain.say("computer.commands", json!({"cmds": [line]}));
    c.pump(T).unwrap();
    c.on_user_event(key(now())).unwrap();
    *h.stamp.borrow_mut() = Some(THEIRS.into());
    *h.place.borrow_mut() = (2, 7);
}

const SENTENCE: &str = r#"type "I want to buy something next week.""#;

#[test]
fn the_rest_of_a_sentence_goes_into_the_same_window_after_the_user_was_elsewhere() {
    let (mut c, mut brain, h) = beside_the_user();
    let line = on_new_frame(&mut c, &mut brain, "c1", SENTENCE);
    leaves_while_echo_types(&mut c, &mut brain, &h, line, 23);
    *h.field.borrow_mut() = Some("I want to buy something".into());
    // The user even clicked in Echo's window meanwhile, and typed nothing there.
    *h.touch.borrow_mut() = Some(now());
    finish(&mut c, 1);
    assert!(c.results[0].ok, "{:?}", c.results);
    assert_eq!(typed(&h), ["I want to buy something", " next week."]);
    assert_eq!(*h.brought.borrow(), [MINE], "Echo's own window, and no other was opened");
    assert!(h.opened.borrow().is_empty());
    assert!(!c.log.iter().any(|l| l.contains("buy")), "no text in the log");
}

#[test]
fn the_rest_is_not_typed_when_the_user_changed_the_text() {
    let (mut c, mut brain, h) = beside_the_user();
    let line = on_new_frame(&mut c, &mut brain, "c1", SENTENCE);
    leaves_while_echo_types(&mut c, &mut brain, &h, line, 23);
    *h.field.borrow_mut() = Some("I want to buy something else".into());
    *h.touch.borrow_mut() = Some(now());
    finish(&mut c, 1);
    let why = "stale_target: typed 23 of 34 characters, then the user clicked or typed in that window";
    assert_eq!(c.results[0].error.as_deref(), Some(why));
    assert_eq!(typed(&h), ["I want to buy something"]);
}

#[test]
fn an_app_that_starts_a_new_window_each_time_is_opened_once_per_request() {
    let (mut c, mut brain, h) = beside_the_user();
    const FIRST: &str = "5:50:5:[0, 0, 9, 9]";
    *h.open_works.borrow_mut() = true;
    h.new_windows.borrow_mut().extend([FIRST.to_string(), "6:60:5:[0, 0, 9, 9]".into(), "7:70:5:[0, 0, 9, 9]".into()]);
    brain.say("computer.commands", json!({"cmds": [cmd("c1", r#"open "notepad""#)]}));
    finish(&mut c, 1);
    *h.stamp.borrow_mut() = Some(THEIRS.into());
    brain.say("computer.commands", json!({"cmds": [cmd("c2", r#"open "Notepad""#)]}));
    finish(&mut c, 2);
    assert!(c.results[1].ok, "{:?}", c.results);
    assert_eq!(c.results[1].observed.as_ref().unwrap()["note"], freefall_client_core::open::SAME_WINDOW);
    assert_eq!((h.opened.borrow().len(), h.stamp.borrow().as_deref()), (1, Some(FIRST)));
    // The user asked for another one.
    let mut again = cmd("c3", r#"open "notepad""#);
    again["new_window"] = json!(true);
    brain.say("computer.commands", json!({"cmds": [again]}));
    finish(&mut c, 3);
    assert_eq!(h.opened.borrow().len(), 2);
    // Another request starts with nothing opened.
    front(&mut c, &mut brain, json!({"op": "look", "fresh": true}));
    brain.say("computer.commands", json!({"cmds": [cmd("c4", r#"open "notepad""#)]}));
    finish(&mut c, 4);
    assert_eq!(h.opened.borrow().len(), 3);
}

#[test]
fn text_is_as_echo_left_it_only_when_nothing_else_changed() {
    use freefall_client_core::backend::left_as_typed;
    assert_eq!(left_as_typed("", "abc", "abc"), Some(3));
    assert_eq!(left_as_typed("one\ntwo", "é!", "one\né!two"), Some(7));
    assert_eq!(left_as_typed("aa", "a", "aaa"), Some(3));
    for now in ["ab", "abcd", "xbc", ""] {
        assert_eq!(left_as_typed("", "abc", now), None, "{now}");
    }
}
