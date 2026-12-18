//! Linux read-only delivery. File descriptors are capabilities. Only hand one
//! to a trusted worker in the same protection domain.
use crate::{Data, Error, Revision, Ticket, View};
use memmap2::Mmap;
use rustix::fs::{fcntl_add_seals, fcntl_get_seals, memfd_create, MemfdFlags, SealFlags};
use std::{fs::File, io::Write, sync::Arc};

const SEALS: SealFlags = SealFlags::WRITE
    .union(SealFlags::SHRINK)
    .union(SealFlags::GROW)
    .union(SealFlags::SEAL);

pub struct Publication {
    file: File,
    ticket: Ticket,
}

impl Publication {
    pub fn publish(revision: Revision, bytes: &[u8]) -> Result<Self, Error> {
        let ticket = Ticket::new(revision, bytes)?;
        let fd = memfd_create(
            "seocho-evidence",
            MemfdFlags::CLOEXEC | MemfdFlags::ALLOW_SEALING,
        )
        .map_err(|_| Error::Unavailable)?;
        let mut file = File::from(fd);
        file.write_all(bytes).map_err(|_| Error::Unavailable)?;
        fcntl_add_seals(&file, SEALS).map_err(|_| Error::Unavailable)?;
        Ok(Self { file, ticket })
    }

    pub fn issue(&self, current: Revision) -> Result<(Ticket, File), Error> {
        self.ticket.check(current)?;
        Ok((
            self.ticket.clone(),
            self.file.try_clone().map_err(|_| Error::Unavailable)?,
        ))
    }
}

impl View {
    /// Validate the independently supplied ticket against a single sealed
    /// descriptor. Never map a path or mutable file.
    pub fn attach(ticket: Ticket, file: File, current: Revision) -> Result<Self, Error> {
        ticket.check(current)?;
        let seals = fcntl_get_seals(&file).map_err(|_| Error::InvalidPayload)?;
        if !seals.contains(SEALS)
            || file.metadata().map_err(|_| Error::Unavailable)?.len() != ticket.len as u64
        {
            return Err(Error::InvalidPayload);
        }
        let data = Mmap::map_if_safe(&file).map_err(|_| Error::InvalidPayload)?;
        ticket.verify(&data)?;
        Ok(Self {
            ticket,
            data: Data::Mapped(Arc::new(data)),
        })
    }
}
