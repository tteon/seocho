use seocho_evidence::{Access, Error, Revision, Ticket, View, MAX_BYTES};
use seocho_lifecycle::{
    ActivateRequest, LifecycleBackend, PointerReader, Scope, SqliteBackend, SystemClock,
};
use std::{path::PathBuf, sync::Arc};
type Test = Result<(), Box<dyn std::error::Error>>;
type Db = SqliteBackend<SystemClock>;

struct Directory(PathBuf);
impl Drop for Directory {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn fixture() -> Result<(Directory, Db, Scope), Box<dyn std::error::Error>> {
    let name = format!(
        "seocho-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_nanos()
    );
    let path = std::env::temp_dir().join(name);
    std::fs::create_dir(&path)?;
    let dir = Directory(path);
    let mut db = Db::create(&dir.0.join("db"), SystemClock)?;
    let scope = Scope::new("a", "items")?;
    activate(&mut db, &scope, None)?;
    Ok((dir, db, scope))
}

fn activate(db: &mut Db, scope: &Scope, expected: Option<(i64, i64)>) -> Test {
    db.activate(&ActivateRequest {
        scope,
        version: "v1",
        fingerprint: &"a".repeat(64),
        expected,
        min_token: None,
    })?;
    Ok(())
}

fn access() -> Access {
    Access {
        actor: "sam".into(),
        purpose: "answer".into(),
        policy_revision: "p1".into(),
        data_snapshot: "s1".into(),
        embedding_model: "bge-v1".into(),
        request_digest: "distinct".into(),
    }
}

fn pin(db: &Db, scope: &Scope) -> Result<Revision, Error> {
    Revision::observe(db, scope, Some(access()))
}

#[test]
fn rechecks_permission_and_distinguishes_every_scope_field() -> Test {
    let (_dir, mut db, scope) = fixture()?;
    let bytes: Arc<[u8]> = Arc::from(b"amount".as_slice());
    let ticket = Ticket::new(pin(&db, &scope)?, &bytes)?;
    let view = View::local(ticket, bytes, pin(&db, &scope)?)?;
    assert_eq!(view.evaluate(|| pin(&db, &scope), <[u8]>::len)?, 6);
    for current in [
        Access {
            actor: "other".into(),
            ..access()
        },
        Access {
            purpose: "export".into(),
            ..access()
        },
        Access {
            policy_revision: "p2".into(),
            ..access()
        },
        Access {
            embedding_model: "model2".into(),
            ..access()
        },
        Access {
            data_snapshot: "s2".into(),
            ..access()
        },
        Access {
            request_digest: "sum".into(),
            ..access()
        },
    ] {
        assert_eq!(
            view.evaluate(
                || Revision::observe(&db, &scope, Some(current.clone())),
                |_| unreachable!()
            ),
            Err::<(), _>(Error::Stale)
        );
    }
    for other in [Scope::new("a", "other")?, Scope::new("b", "items")?] {
        activate(&mut db, &other, None)?;
        assert_eq!(
            view.evaluate(|| pin(&db, &other), <[u8]>::len),
            Err(Error::Stale)
        );
    }
    let mut n = 0;
    let result = view.evaluate(
        || {
            n += 1;
            Revision::observe(&db, &scope, (n == 1).then(access))
        },
        <[u8]>::len,
    );
    assert_eq!(result, Err(Error::Denied));
    assert_eq!(n, 2);
    Ok(())
}

#[test]
fn concurrent_rotation_with_same_version_and_content_discards_result() -> Test {
    let (dir, db, scope) = fixture()?;
    let view = View::local(
        Ticket::new(pin(&db, &scope)?, b"abc")?,
        Arc::from(b"abc".as_slice()),
        pin(&db, &scope)?,
    )?;
    let mut writer = Db::open(&dir.0.join("db"), SystemClock)?;
    let mut committed = false;
    let result = view.evaluate(
        || pin(&db, &scope),
        |_| {
            committed = activate(&mut writer, &scope, Some((0, 0))).is_ok();
            42
        },
    );
    assert!(committed);
    assert_eq!(result, Err(Error::Stale));
    assert!(activate(&mut writer, &scope, Some((0, 0))).is_err());
    Ok(())
}

#[test]
fn read_only_worker_observes_committed_rotation() -> Test {
    let (dir, mut writer, scope) = fixture()?;
    let missing = dir.0.join("missing");
    assert!(PointerReader::open(&missing).is_err());
    assert!(!missing.exists());
    let empty = dir.0.join("empty");
    std::fs::write(&empty, [])?;
    assert!(PointerReader::open(&empty).is_err());

    let reader = PointerReader::open(writer.path())?;
    let observe = || Revision::observe_reader(&reader, &scope, Some(access()));
    assert_eq!(observe()?, pin(&writer, &scope)?);
    assert_eq!(
        Revision::observe_reader(&reader, &scope, None),
        Err(Error::Denied)
    );
    let ticket = Ticket::new(pin(&writer, &scope)?, b"abc")?;
    let view = View::local(ticket, Arc::from(b"abc".as_slice()), observe()?)?;
    assert_eq!(view.evaluate(observe, <[u8]>::len)?, 3);
    let outcome = view.evaluate(observe, |_| activate(&mut writer, &scope, Some((0, 0))));
    assert!(matches!(outcome, Err(Error::Stale)));
    assert_eq!(observe()?, pin(&writer, &scope)?);
    Ok(())
}

#[test]
fn invalid_inputs_are_rejected() -> Test {
    let (_dir, db, scope) = fixture()?;
    assert_eq!(Revision::observe(&db, &scope, None), Err(Error::Denied));
    assert_eq!(
        Revision::observe(
            &db,
            &scope,
            Some(Access {
                actor: " ".into(),
                ..access()
            })
        ),
        Err(Error::InvalidContext)
    );
    assert_eq!(
        Ticket::new(pin(&db, &scope)?, &[]),
        Err(Error::InvalidPayload)
    );
    assert_eq!(
        Ticket::from_digest(pin(&db, &scope)?, MAX_BYTES + 1, [0; 32]),
        Err(Error::InvalidPayload)
    );
    assert!(matches!(
        View::local(
            Ticket::new(pin(&db, &scope)?, b"abc")?,
            Arc::from(b"abd".as_slice()),
            pin(&db, &scope)?
        ),
        Err(Error::InvalidPayload)
    ));
    Ok(())
}

#[cfg(target_os = "linux")]
mod linux {
    use super::*;
    use seocho_evidence::Publication;
    use std::{
        fs::File,
        io::Write,
        process::{Command, Stdio},
    };

    #[test]
    fn read_in_child() -> Test {
        let Some(path) = std::env::var_os("SEOCHO_TEST_EVIDENCE_DB") else {
            return Ok(());
        };
        let db = PointerReader::open(std::path::Path::new(&path))?;
        let scope = Scope::new("a", "items")?;
        let observe = || Revision::observe_reader(&db, &scope, Some(access()));
        let ticket = Ticket::new(observe()?, b"abc")?;
        let view = View::attach(ticket, File::open("/proc/self/fd/0")?, observe()?)?;
        for _ in 0..20 {
            assert_eq!(
                view.evaluate(observe, |v| v.iter().map(|b| u64::from(*b)).sum::<u64>())?,
                294
            );
        }
        Ok(())
    }

    #[test]
    fn four_processes_one_publication_and_no_partial_writes() -> Test {
        let (dir, db, scope) = fixture()?;
        let publication = Publication::publish(pin(&db, &scope)?, b"abc")?;
        let mut workers = Vec::new();
        for _ in 0..4 {
            let (_, mut file) = publication.issue(pin(&db, &scope)?)?;
            assert!(file.write_all(b"bad").is_err());
            assert!(file.set_len(1).is_err());
            let child = Command::new(std::env::current_exe()?)
                .args(["--exact", "linux::read_in_child", "--quiet"])
                .env("SEOCHO_TEST_EVIDENCE_DB", dir.0.join("db"))
                .stdin(Stdio::from(file))
                .stdout(Stdio::piped())
                .spawn()?;
            workers.push(child);
        }
        drop(publication);
        for child in workers {
            let result = child.wait_with_output()?;
            assert!(
                result.status.success(),
                "{:?}",
                String::from_utf8_lossy(&result.stdout)
            );
            assert!(String::from_utf8_lossy(&result.stdout).contains("1 passed"));
        }
        Ok(())
    }

    #[test]
    fn refuses_unsealed_and_substituted_files() -> Test {
        use rustix::fs::{memfd_create, MemfdFlags};
        let (_dir, db, scope) = fixture()?;
        let publication = Publication::publish(pin(&db, &scope)?, b"abc")?;
        let other = Publication::publish(pin(&db, &scope)?, b"def")?;
        let (ticket, _) = publication.issue(pin(&db, &scope)?)?;
        let (_, file) = other.issue(pin(&db, &scope)?)?;
        let mut mutable = File::from(memfd_create("mutable", MemfdFlags::ALLOW_SEALING)?);
        mutable.write_all(b"abc")?;
        for invalid in [file, mutable] {
            assert!(matches!(
                View::attach(ticket.clone(), invalid, pin(&db, &scope)?),
                Err(Error::InvalidPayload)
            ));
        }
        Ok(())
    }
}
