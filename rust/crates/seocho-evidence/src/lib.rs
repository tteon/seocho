//! Scoped immutable evidence for trusted workers. The caller supplies a fresh
//! authorization decision at each boundary. This crate never grants access,
//! mints tokens, stores a durable pointer or starts a service.
#![forbid(unsafe_code)]

use seocho_lifecycle::{Clock, LifecycleError, PointerReader, PointerView, Scope, SqliteBackend};
use sha2::{Digest, Sha256};
use std::sync::Arc;

#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "linux")]
pub use linux::Publication;

pub const MAX_BYTES: usize = 256 * 1024 * 1024;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Denied,
    Stale,
    InvalidContext,
    InvalidPayload,
    Unavailable,
}

/// Values supplied by the trusted host after resolving the current identity.
/// Bind to a request shape too, e.g. distinct count vs full list.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Access {
    pub actor: String,
    pub purpose: String,
    pub policy_revision: String,
    pub data_snapshot: String,
    pub embedding_model: String,
    pub request_digest: String,
}

/// Full identity of one read. A repeated version string does not permit reuse
/// after a rollback because the authority advances its fencing token.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Revision {
    scope: Scope,
    pointer: seocho_lifecycle::PointerView,
    access: Access,
}

impl Revision {
    /// Pass None for a denied read. A missing or corrupt pointer fails closed.
    pub fn observe<C: Clock>(
        db: &SqliteBackend<C>,
        scope: &Scope,
        permitted: Option<Access>,
    ) -> Result<Self, Error> {
        Self::from_pointer(scope, permitted, || db.pointer(scope))
    }

    /// Use the read-only handle in workers that never publish activations.
    pub fn observe_reader(
        db: &PointerReader,
        scope: &Scope,
        permitted: Option<Access>,
    ) -> Result<Self, Error> {
        Self::from_pointer(scope, permitted, || db.pointer(scope))
    }

    fn from_pointer(
        scope: &Scope,
        permitted: Option<Access>,
        read: impl FnOnce() -> Result<Option<PointerView>, LifecycleError>,
    ) -> Result<Self, Error> {
        let access = permitted.ok_or(Error::Denied)?;
        let pointer = read()
            .map_err(|_| Error::Unavailable)?
            .ok_or(Error::Stale)?;
        if [
            scope.workspace_id(),
            scope.package_id(),
            &pointer.version,
            &pointer.fingerprint,
            &access.actor,
            &access.purpose,
            &access.policy_revision,
            &access.data_snapshot,
            &access.embedding_model,
            &access.request_digest,
        ]
        .iter()
        .any(|v| v.trim().is_empty())
            || pointer.generation < 0
            || pointer.epoch < 0
            || pointer.fencing_token.get() == 0
        {
            return Err(Error::InvalidContext);
        }
        Ok(Self {
            scope: scope.clone(),
            pointer,
            access,
        })
    }
}

/// Keep this in an authenticated control channel, independent of the data FD.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ticket {
    revision: Revision,
    digest: [u8; 32],
    len: usize,
}

impl Ticket {
    pub fn new(revision: Revision, bytes: &[u8]) -> Result<Self, Error> {
        Self::from_digest(revision, bytes.len(), Sha256::digest(bytes).into())
    }

    /// The host must authenticate all three fields separately from the FD.
    pub fn from_digest(revision: Revision, len: usize, digest: [u8; 32]) -> Result<Self, Error> {
        if !(1..=MAX_BYTES).contains(&len) {
            return Err(Error::InvalidPayload);
        }
        Ok(Self {
            revision,
            digest,
            len,
        })
    }

    fn check(&self, current: Revision) -> Result<(), Error> {
        if current != self.revision {
            return Err(Error::Stale);
        }
        Ok(())
    }

    fn verify(&self, bytes: &[u8]) -> Result<(), Error> {
        if bytes.len() != self.len || <[u8; 32]>::from(Sha256::digest(bytes)) != self.digest {
            return Err(Error::InvalidPayload);
        }
        Ok(())
    }
}

#[derive(Clone)]
enum Data {
    Local(Arc<[u8]>),
    #[cfg(target_os = "linux")]
    Mapped(Arc<memmap2::Mmap>),
}

/// Clones retain the allocation or mapping. No file is reopened between uses.
#[derive(Clone)]
pub struct View {
    ticket: Ticket,
    data: Data,
}

impl View {
    pub fn local(ticket: Ticket, bytes: Arc<[u8]>, current: Revision) -> Result<Self, Error> {
        ticket.check(current)?;
        ticket.verify(&bytes)?;
        Ok(Self {
            ticket,
            data: Data::Local(bytes),
        })
    }

    /// Compute must have no external side effects. A stale result is discarded.
    /// The second observation is the acceptance point. An external commit or
    /// network send still needs its own policy and transaction boundary.
    pub fn evaluate<T>(
        &self,
        mut observe: impl FnMut() -> Result<Revision, Error>,
        compute: impl FnOnce(&[u8]) -> T,
    ) -> Result<T, Error> {
        self.ticket.check(observe()?)?;
        let bytes: &[u8] = match &self.data {
            Data::Local(data) => data,
            #[cfg(target_os = "linux")]
            Data::Mapped(data) => data,
        };
        let value = compute(bytes);
        self.ticket.check(observe()?)?;
        Ok(value)
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "evidence: {self:?}")
    }
}

impl std::error::Error for Error {}
