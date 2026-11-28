// SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>

#include "common/logging/log.h"
#include "common/types.h"

#ifdef _WIN32
extern "C" __declspec(dllimport) unsigned long __stdcall GetCurrentProcessorNumber(void);
#else
#include <sched.h>
#endif

/**
 * Lightweight performance counters used to find what causes slow frames.
 *
 * Counters are accumulated by the emulator threads and drained on every guest flip. The
 * presenter logs a summary once per second, plus a breakdown of every frame slower than
 * SlowFrameMs, so a slowdown can be attributed to shader compilation, GPU synchronization,
 * readbacks, page faults or uploads.
 */
namespace Common::Perf {

enum Counter : u32 {
    ShaderCompiles,
    ShaderCompileNs,
    PipelineCreates,
    PipelineCreateNs,
    PipelineStallNs,
    PipelineSkips,
    GpuWaits,
    GpuWaitNs,
    GpuBusyNs,
    GpuSpinNs,
    ReadbackReads,
    ReadbackWrites,
    ReadbackDiscards,
    ReadbackStallNs,
    ReadbackQueueNs,
    ReadbackSyncNs,
    ReadbackBytes,
    ReadbackAsync,
    ReadbackAsyncWaitNs,
    ReadbackAsyncRetries,
    ReadbackPrefetches,
    ReadbackPrefetchFlushes,
    ReadbackPrefetchHits,
    ReadbackDiscardsBlocked,
    FaultReads,
    FaultWrites,
    ProtectCalls,
    ProtectNs,
    BufferUploads,
    BufferUploadBytes,
    BufferUploadNs,
    ImageRefreshes,
    ImageRefreshNs,
    ImageUploadBytes,
    ImageCreates,
    BarrierCalls,
    BarrierSubresources,
    BarriersEmitted,
    BarrierFastPath,
    BarrierMemoHit,
    BarrierDirtyPath,
    HotPagePromotions,
    HotPageDemotions,
    UploadEpochs,
    ReadbackQueueSubmits,
    ReadbackQueueFlushes,
    // Sources of upload epochs, see VideoCore::NextUploadEpoch.
    EpochGfxSubmits,
    EpochAscSubmits,
    EpochCpuWaits,
    EpochSemaphoreWaits,
    EpochRewinds,
    // Waits that did not start an epoch: label written by the command processor, video out.
    EpochCpWaitsSkipped,
    EpochVoWaitsSkipped,
    // Small read only buffers copied in the stream buffer at each binding.
    StreamCopies,
    StreamCopyBytes,
    StreamReuses,
    StreamReuseBytes,
    StreamCleanCopies,
    StreamArenaBinds,
    // Clean ranges copied anyway because reading them in place needed a barrier.
    StreamBarrierAvoided,
    // Hot pages compared with their last upload at a new epoch.
    HotPageHashSkips,
    HotPageHashUploads,
    HotPageHashMismatches,
    HostWrites,
    // Written buffer bindings the GPU already owned (no locking needed).
    WrittenRangeSkips,
    // Texture cache invalidations (guest write faults, GPU writes) of pages without images,
    // answered without its lock, and those that took it.
    TexInvalidateSkips,
    TexInvalidateLocked,
    // Pipeline barriers of buffer memory (each ends the render pass), and those caused by an
    // upload or copy overlapping earlier accesses.
    BufferBarrierFlushes,
    CopyBarrierFlushes,
    // Guest frames not yet processed by the command processor, summed at each frame end, and
    // time guest frame ends waited for it (max_gpu_lag_frames).
    GpuLagFrames,
    GpuLagSamples,
    GpuLagWaitNs,
    // Asynchronous compute submissions started by the command processor, the time they waited
    // to start since the guest submitted them, the command processor time spent in them, and the
    // times the graphics queue gave way to them (asc_yield_packets).
    AscStarts,
    AscStartDelayNs,
    AscBusyNs,
    GfxYields,
    // Guest occlusion queries counted by the GPU (real_occlusion), the Vulkan queries they used
    // (one per rendering scope and per dump of an overlapping query), the counting segments that
    // could not start, the queries reported with emulated counters (all samples visible), and the
    // command processor waits for counted results satisfied without waiting for the GPU (and
    // those that had to read the results back).
    OcclusionQueries,
    OcclusionSegments,
    OcclusionDropped,
    OcclusionEmulated,
    OcclusionWaitsSkipped,
    OcclusionWaitsRead,
    // Command processor waits on memory satisfied whatever its value (sync points), skipped
    // without reading it.
    WaitsTrivial,
    // Sync memo: read only buffer bindings found up to date without walking the page tracking
    // tables, and those that had to (then remembered).
    SyncMemoHits,
    SyncMemoMisses,
    // Shader permutation memo: stages whose permutation was found from the hash of their
    // resource descriptors instead of specializing them again, and those specialized.
    SpecMemoHits,
    SpecMemoMisses,
    // Region summary: read only buffer bindings skipped without visiting any region (no region
    // of their range has CPU modified pages).
    RegionSummarySkips,
    // Shader stage lookups (PipelineCache::GetProgram) and the user data dwords flattened.
    // Scout: submissions read ahead, draws precomputed, time spent, submissions the command
    // processor was already past; command processor side: stage lookups taken from the scout,
    // entries whose inputs did not match (stale), draws without entry (scout behind), and
    // submissions whose entries stopped being used (another path through the commands).
    ScoutSubmissions,
    ScoutDraws,
    ScoutBusyNs,
    ScoutLate,
    ScoutHits,
    ScoutStale,
    ScoutMisses,
    ScoutBehind,
    ScoutDesyncs,
    SpecCalls,
    SpecFlatDwords,
    // Texture binding memo: textures bound again with the same descriptor while the texture
    // cache did not change, found without searching the cache, and the others (searched, then
    // remembered).
    TexMemoHits,
    TexMemoMisses,
    // Write merge (readback_write_merge): pages whose content was kept when a guest write
    // discarded their GPU data (and those not kept, too many), pages uploaded with a merge, bytes
    // the GPU wrote that these uploads left on the GPU, and bytes the GPU wrote that the guest
    // changed since (uploaded).
    MergeSnapshots,
    MergeSnapshotsSkipped,
    MergePages,
    MergeKeptBytes,
    MergeGuestBytes,
    // Threaded recording: command batches given to the recording thread, the commands in them,
    // the times the command processor waited for it to record the session itself, how long, and
    // the time the recording thread spent recording and submitting.
    RecorderJobs,
    RecorderCommands,
    RecorderSyncs,
    RecorderSyncNs,
    RecorderBusyNs,
    // Times the command processor woke the sleeping recording thread (a system call each).
    RecorderWakes,
    // Upload worker (async_uploads): buffer uploads whose page protection and copy to staging
    // memory another thread did, their bytes, the pages it protected, the time it spent, and the
    // time submissions waited for it.
    AsyncUploadJobs,
    AsyncUploadBytes,
    AsyncUploadPages,
    AsyncUploadBusyNs,
    AsyncUploadWaitNs,
    // Binds recorded in the command buffers through CommandRecorder (pipelines, push constants,
    // vertex inputs), and those left out because the command buffer already had them
    // (skip_redundant_binds).
    PipelineBinds,
    PipelineBindsSkipped,
    ConstantPushes,
    ConstantPushesSkipped,
    VertexInputSets,
    VertexInputSetsSkipped,
    DescriptorPushes,
    DescriptorPushesSkipped,
    // Shader params memo (shader_params_memo): stage programs found without reading their code
    // again, and the others.
    ParamsMemoHits,
    ParamsMemoMisses,
    // Draws without vertices and dispatches without workgroups (left out with
    // skip_empty_draws).
    EmptyDraws,
    EmptyDispatches,
    // Stage lookups the scout resolved, taken as is (scout_fast), and draws whose pipeline was
    // the last one (pipeline_key_memo).
    ScoutFast,
    PipelineKeyMemoHits,
    // Draws whose resource lookups were prefetched from the scout's entries a draw ahead, and
    // texture memo keys taken from the scout instead of being hashed (bind_prefetch).
    PrefetchedDraws,
    ScoutTexKeys,
    // Draws without context register change since the draw before, and with its pipeline
    // (what a fast path for such draws could skip). DrawsSameStageRegs also requires the
    // enabled stages' program address and user-data words to match. Guest memory those
    // words point at is not included.
    DrawsSameContext,
    DrawsSamePipeline,
    DrawsSameStageRegs,
    // Time inside an already-found stage program: refreshing the flattened user-data
    // table, and building the specialization words that confirm the permutation.
    StageFlatNs,
    StageSelectNs,
    // Whole stage lookup around those two pieces: reading the shader header, and GetProgram.
    StageParamsNs,
    StageProgramNs,
    // Inside GetProgram, outside the flatten and specialization-word extract:
    // building runtime info, and comparing it with the remembered permutation.
    StageRuntimeNs,
    StageMatchNs,
    // ObtainBuffer page walks for a small read: GPU ownership, then CPU-clean for an in-place bind.
    ObtainGpuNs,
    ObtainCleanNs,
    // Uploading a buffer the stream path did not answer.
    ObtainSyncNs,
    // Whole BindTextures call, only while the performance log is on.
    BindTexCalls,
    BindTexNs,
    // Render and depth targets found again from the registers of the draw before (rt_memo),
    // and the others.
    RtMemoHits,
    RtMemoMisses,
    // Protections applied after the region lock was released (late_protect).
    LateProtects,
    // Guest readbacks by the state of the graphics submission that last wrote their window when
    // they are requested: executed by the GPU, submitted to the driver, handed to the recording
    // thread, or in the command buffer being recorded.
    ReadbackProducerDone,
    ReadbackProducerSubmitted,
    ReadbackProducerQueued,
    ReadbackProducerCurrent,
    // Demand readbacks whose CP visit found nothing left to download.
    ReadbackCpEmpty,
    // readback_queue: guest readbacks copied by the readback queue, those copied by the graphics
    // command buffer because their data was not submitted yet, and readbacks written to guest
    // memory before an earlier one (different window) still in flight.
    ReadbackQueueReads,
    ReadbackQueueFallbacks,
    ReadbackOutOfOrder,
    // gpu_profile: GPU time of the submissions (busy time without overlaps), their number, those
    // carrying readbacks and their GPU time, submissions already in flight when one is submitted
    // (summed), and the GPU time of the compute dispatches.
    GpuProfileBusyNs,
    GpuProfileSessions,
    GpuProfileSessionNs,
    GpuProfileReadbackSessions,
    GpuProfileReadbackNs,
    GpuProfileInFlight,
    GpuProfileComputeNs,
    GpuProfileDispatches,
    // readback_relaxed_sites: guest reads let through without waiting for the GPU, pages of them
    // given the new data when its download landed, and pages left as they were (changed since).
    ReadbackRelaxed,
    ReadbackRelaxedRefreshes,
    ReadbackRelaxedSkips,
    // asc_queue: dispatches of the guest's compute queues run on the compute queue, those kept
    // on the graphics queue (images, HLE...), submissions of the compute queue, waits of each
    // queue on the other, sessions flushed early for a wait, words of guest memory the compute
    // queue touched for the first time.
    AscQueueDispatches,
    AscQueueFallbacks,
    ComputeQueueSubmits,
    CrossWaitsGraphics,
    CrossWaitsCompute,
    CrossQueueFlushes,
    CrossQueueFirstTouches,
    GuestFileReads,
    GuestFileBytes,
    GuestFileReadNs,
    GuestFilePrepareNs,
    GuestFileCopyNs,
    StagingAllocations,
    StagingAllocationNs,
    UploadProtectionNs,
    UploadCopyNs,
    // Exact runtime snapshots: successful cross-epoch params checks, full scans, bytes checked;
    // repeated specialization selections, and immutable flat-buffer uploads reused/copied.
    ParamsMemoRevalidated,
    ParamsHeaderScans,
    ParamsValidationBytes,
    SelectionMemoHits,
    SelectionMemoMisses,
    FlatbufMemoHits,
    FlatbufMemoMisses,
    FlatbufMemoSavedBytes,
    ComputeCompilesQueued,
    ComputeBindsDeferred,
    ComputeBindWaits,
    ComputeBindWaitNs,
    ComputeCompileQueueWaitNs,
    // Recorder backlog waits are not compute compiler queue waits.
    RecorderQueueWaitNs,
    // V1 candidates: actual buffer bindings skipped and copied-range dependency selection.
    VertexBufferBinds,
    VertexBufferBindsSkipped,
    IndexBufferBinds,
    IndexBufferBindsSkipped,
    ReadbackDependencyChecks,
    ReadbackDependenciesReduced,
    ReadbackDependencyFallbacks,
    ReadbackQueuePromotions,
    WriterFootprintProven,
    WriterFootprintFallbacks,
    WriterFootprintNarrowed,
    // V2: first-use warmup coverage, compiler scheduling and precise demand-page prefetch.
    ComputeWarmFirstUses,
    ComputeColdFirstUses,
    ComputeNewPrograms,
    ComputeNewPermutations,
    ComputePriorityJobs,
    ComputeRuntimeCompileJobs,
    ComputeRuntimeQueueNs,
    ComputeDriverCompiles,
    ComputeDriverCompileNs,
    ComputeShaderCompiles,
    ComputeShaderCompileNs,
    ReadbackPagePrefetches,
    ReadbackPagePrefetchBytes,
    ReadbackPagePrefetchHits,
    ReadbackPagePrefetchFinished,
    ReadbackCompletionRequests,
    ReadbackCompletionQueueNs,
    ComputeBarriersNarrowed,
    ComputeBarriersFallback,
    CommandSharpsDecoded,
    CommandSharpsReused,
    CommandSharpsFallback,
    FeedbackCheckpointAttempts,
    FeedbackCheckpointSubmits,
    FeedbackWriterHits,
    FeedbackWriterFallbacks,
    FeedbackWriterReductions,
    /// readback_done_page: fault sized to the page remainder, and GPU copies expanded to a
    /// fully GPU-owned page when its writers are done.
    ReadbackDonePageFaults,
    ReadbackDonePageExpands,
    /// readback_done_batch: done small demand reads joined into one readback-queue submit.
    ReadbackDoneBatchJoins,
    ReadbackDoneBatchGroups,
    /// pipeline_flat_reuse: direct VS+PS draws that kept the same key inputs.
    PipelineReuseHits,
    PipelineReuseMisses,
    /// FlushBarriers while a render pass is open, and the kind of barrier recorded.
    PassBreakFlushes,
    ImageBarrierFlushes,
    BufferOnlyFlushes,
    /// Buffer-only FlushBarriers, split by the call that asked for it.
    BufferFlushSubmit,
    BufferFlushDraw,
    BufferFlushCompute,
    BufferFlushCopy,
    BufferFlushImage,
    BufferFlushOther,
    /// Image FlushBarriers, split by the call that asked for it.
    ImageFlushSubmit,
    ImageFlushDraw,
    ImageFlushCompute,
    ImageFlushCopy,
    ImageFlushImage,
    ImageFlushOther,
    /// Finer split of FlushFor that used to be lumped into Image.
    ImageFlushTransit,
    ImageFlushUpload,
    ImageFlushDownload,
    ImageFlushBlit,
    ImageFlushClear,
    ImageFlushSamples,
    ImageFlushFeedback,
    ImageFlushPresent,
    ImageFlushTile,
    /// BeginRendering actually opened a pass, or kept the one already open.
    RenderPassBegins,
    RenderPassKeeps,
    /// pending_image_merge: a second transition of the same image and layout widened the
    /// barrier already waiting, instead of submitting it first. Misses still submitted it.
    PendingImageMerges,
    PendingImageMergeMisses,
    CounterCount,
};

/**
 * Counters are kept per thread and summed when read: counting is then a plain addition (no
 * locked instruction, which would also wait for the pending writes of the thread to GPU memory
 * to complete). A thread's counters are only written by that thread; the reporter reads them
 * from another thread (each read is atomic, the sums are approximate by a few events).
 */
struct ThreadCounters {
    std::array<std::atomic<u64>, CounterCount> values{};
};

constexpr size_t MaxCounterThreads = 256;

struct CounterRegistry {
    std::array<ThreadCounters, MaxCounterThreads> threads{};
    std::atomic<size_t> num_threads{0};
    /// Threads beyond the slots share the last slot, counted with locked additions.
    std::atomic<bool> overflow{false};
};

inline CounterRegistry& Registry() {
    static CounterRegistry registry{};
    return registry;
}

/// Counters of the calling thread (a slot taken at its first count; no allocation, this may run
/// in a fault handler).
inline ThreadCounters* LocalCounters(bool& shared) {
    thread_local ThreadCounters* local = nullptr;
    thread_local bool local_shared = false;
    if (local == nullptr) [[unlikely]] {
        auto& registry = Registry();
        const size_t index = registry.num_threads.fetch_add(1, std::memory_order_acq_rel);
        if (index < MaxCounterThreads - 1) {
            local = &registry.threads[index];
        } else {
            local = &registry.threads[MaxCounterThreads - 1];
            local_shared = true;
            registry.overflow.store(true, std::memory_order_relaxed);
        }
    }
    shared = local_shared;
    return local;
}

/// O02 path receipts that must remain visible in lightweight captures (perf_log = 0).
/// Official lightweight BA/AB needs these in the status JSON even when perf_log is off;
/// they use process-wide atomics and never take a per-thread counter slot.
/// Other Perf counters remain gated.
inline bool IsLightweightReceipt(Counter counter) {
    return counter == WriterFootprintProven ||
           counter == WriterFootprintFallbacks ||
           counter == WriterFootprintNarrowed ||
           counter == ReadbackDonePageFaults ||
           counter == ReadbackDonePageExpands ||
           counter == ReadbackDoneBatchJoins ||
           counter == ReadbackDoneBatchGroups ||
           counter == PipelineReuseHits ||
           counter == PipelineReuseMisses ||
           counter == PassBreakFlushes ||
           counter == ImageBarrierFlushes ||
           counter == BufferOnlyFlushes ||
           counter == BufferFlushSubmit ||
           counter == BufferFlushDraw ||
           counter == BufferFlushCompute ||
           counter == BufferFlushCopy ||
           counter == BufferFlushImage ||
           counter == BufferFlushOther ||
           counter == ImageFlushSubmit ||
           counter == ImageFlushDraw ||
           counter == ImageFlushCompute ||
           counter == ImageFlushCopy ||
           counter == ImageFlushImage ||
           counter == ImageFlushOther ||
           counter == ImageFlushTransit ||
           counter == ImageFlushUpload ||
           counter == ImageFlushDownload ||
           counter == ImageFlushBlit ||
           counter == ImageFlushClear ||
           counter == ImageFlushSamples ||
           counter == ImageFlushFeedback ||
           counter == ImageFlushPresent ||
           counter == ImageFlushTile ||
           counter == RenderPassBegins ||
           counter == RenderPassKeeps ||
           counter == PendingImageMerges ||
           counter == PendingImageMergeMisses;
}

inline std::atomic<u64>& LightweightReceipt(Counter counter) {
    static std::atomic<u64> writer_footprint_proven{0};
    static std::atomic<u64> writer_footprint_fallbacks{0};
    static std::atomic<u64> writer_footprint_narrowed{0};
    static std::atomic<u64> readback_done_page_faults{0};
    static std::atomic<u64> readback_done_page_expands{0};
    static std::atomic<u64> readback_done_batch_joins{0};
    static std::atomic<u64> readback_done_batch_groups{0};
    static std::atomic<u64> pipeline_reuse_hits{0};
    static std::atomic<u64> pipeline_reuse_misses{0};
    static std::atomic<u64> pass_break_flushes{0};
    static std::atomic<u64> image_barrier_flushes{0};
    static std::atomic<u64> buffer_only_flushes{0};
    static std::atomic<u64> buffer_flush_submit{0};
    static std::atomic<u64> buffer_flush_draw{0};
    static std::atomic<u64> buffer_flush_compute{0};
    static std::atomic<u64> buffer_flush_copy{0};
    static std::atomic<u64> buffer_flush_image{0};
    static std::atomic<u64> buffer_flush_other{0};
    static std::atomic<u64> image_flush_submit{0};
    static std::atomic<u64> image_flush_draw{0};
    static std::atomic<u64> image_flush_compute{0};
    static std::atomic<u64> image_flush_copy{0};
    static std::atomic<u64> image_flush_image{0};
    static std::atomic<u64> image_flush_other{0};
    static std::atomic<u64> image_flush_transit{0};
    static std::atomic<u64> image_flush_upload{0};
    static std::atomic<u64> image_flush_download{0};
    static std::atomic<u64> image_flush_blit{0};
    static std::atomic<u64> image_flush_clear{0};
    static std::atomic<u64> image_flush_samples{0};
    static std::atomic<u64> image_flush_feedback{0};
    static std::atomic<u64> image_flush_present{0};
    static std::atomic<u64> image_flush_tile{0};
    static std::atomic<u64> render_pass_begins{0};
    static std::atomic<u64> render_pass_keeps{0};
    static std::atomic<u64> pending_image_merges{0};
    static std::atomic<u64> pending_image_merge_misses{0};
    switch (counter) {
    case WriterFootprintProven:
        return writer_footprint_proven;
    case WriterFootprintFallbacks:
        return writer_footprint_fallbacks;
    case WriterFootprintNarrowed:
        return writer_footprint_narrowed;
    case ReadbackDonePageFaults:
        return readback_done_page_faults;
    case ReadbackDonePageExpands:
        return readback_done_page_expands;
    case ReadbackDoneBatchJoins:
        return readback_done_batch_joins;
    case ReadbackDoneBatchGroups:
        return readback_done_batch_groups;
    case PipelineReuseHits:
        return pipeline_reuse_hits;
    case PipelineReuseMisses:
        return pipeline_reuse_misses;
    case PassBreakFlushes:
        return pass_break_flushes;
    case ImageBarrierFlushes:
        return image_barrier_flushes;
    case BufferOnlyFlushes:
        return buffer_only_flushes;
    case BufferFlushSubmit:
        return buffer_flush_submit;
    case BufferFlushDraw:
        return buffer_flush_draw;
    case BufferFlushCompute:
        return buffer_flush_compute;
    case BufferFlushCopy:
        return buffer_flush_copy;
    case BufferFlushImage:
        return buffer_flush_image;
    case BufferFlushOther:
        return buffer_flush_other;
    case ImageFlushSubmit:
        return image_flush_submit;
    case ImageFlushDraw:
        return image_flush_draw;
    case ImageFlushCompute:
        return image_flush_compute;
    case ImageFlushCopy:
        return image_flush_copy;
    case ImageFlushImage:
        return image_flush_image;
    case ImageFlushOther:
        return image_flush_other;
    case ImageFlushTransit:
        return image_flush_transit;
    case ImageFlushUpload:
        return image_flush_upload;
    case ImageFlushDownload:
        return image_flush_download;
    case ImageFlushBlit:
        return image_flush_blit;
    case ImageFlushClear:
        return image_flush_clear;
    case ImageFlushSamples:
        return image_flush_samples;
    case ImageFlushFeedback:
        return image_flush_feedback;
    case ImageFlushPresent:
        return image_flush_present;
    case ImageFlushTile:
        return image_flush_tile;
    case RenderPassBegins:
        return render_pass_begins;
    case RenderPassKeeps:
        return render_pass_keeps;
    case PendingImageMerges:
        return pending_image_merges;
    case PendingImageMergeMisses:
        return pending_image_merge_misses;
    default:
        return pending_image_merge_misses;
    }
}


/// Sum of the counter over all threads.
inline u64 Total(Counter counter) {
    if (IsLightweightReceipt(counter)) {
        return LightweightReceipt(counter).load(std::memory_order_relaxed);
    }
    auto& registry = Registry();
    const size_t num_threads =
        std::min(registry.num_threads.load(std::memory_order_acquire), MaxCounterThreads);
    u64 total = 0;
    for (size_t i = 0; i < num_threads; ++i) {
        total += registry.threads[i].values[counter].load(std::memory_order_relaxed);
    }
    return total;
}

/// Parameters that can be changed while the game runs (perf_tuning.ini in the user folder), to
/// compare strategies without restarting the game.
struct Tuning {
    /// Size of the window downloaded around a precise readback, a power of two.
    std::atomic<u64> readback_window_bytes{512 * 1024};
    /// See GPUSettings::readbacks_write_discard.
    std::atomic<bool> readback_write_discard{false};
    /// perf_tuning.ini sets readback_write_discard: the emulator settings do not override it.
    std::atomic<bool> readback_write_discard_from_ini{false};
    /// With readback_write_discard: the bytes the GPU wrote in a page whose GPU data a guest
    /// write discarded stay on the GPU. The next upload of the page only sends the bytes outside
    /// them and those the guest changed, instead of overwriting the GPU results with the stale
    /// guest copy (pages shared by guest data and GPU results).
    std::atomic<bool> readback_write_merge{false};
    // GPU modified ranges stay known while their download is in flight (BufferCache).
    std::atomic<bool> readback_keep_ranges{false};
    /// Readbacks requested by guest threads wait for the GPU on that thread, so the command
    /// processor keeps working meanwhile.
    std::atomic<bool> async_readbacks{true};
    /// Memory the guest read back recently is downloaded again at fence points, so later reads
    /// find it ready (requires async_readbacks).
    std::atomic<bool> readback_prefetch{true};
    /// 0: pipelines are compiled on the command processor thread, which stalls meanwhile.
    /// 1: graphics pipelines are compiled by worker threads and draws using a pipeline that is
    /// not ready yet are skipped. 2: same for compute pipelines and dispatches.
    std::atomic<u32> async_pipelines{2};
    /// How long the command processor waits for a new pipeline before skipping its work.
    std::atomic<u32> async_pipeline_wait_us{3000};
    /// Prepare actual compute pipelines in parallel, retaining their work. Commands wait
    /// before binding a handle; no dispatch is skipped. Independent of async_pipelines.
    std::atomic<bool> compute_compile_parallel{false};
    /// Records a GPU checkpoint before each draw and dispatch, reported with the device fault
    /// information when the GPU crashes (device lost).
    std::atomic<bool> gpu_checkpoints{false};
    /// Logs the buffers and images bound to the shaders with these hashes (a few times), and the
    /// shaders that later write the buffers they read.
    std::array<std::atomic<u64>, 4> trace_shaders{};
    /// Particle trace: guest reads of GPU written memory (readbacks) overlapping the guest range
    /// [trace_reads_lo, trace_reads_hi) are logged with the bytes the guest gets and the frame.
    std::atomic<u64> trace_reads_lo{};
    std::atomic<u64> trace_reads_hi{};
    std::atomic<u64> trace_writer_word{};
    /// Particle trace: the indirect draws of this pixel shader log their arguments (as guest
    /// memory has them) each frame, 0: off.
    std::atomic<u64> trace_draw{};
    /// Frame x-ray: guest addresses of images written to disk (raw) at the end of each dumped
    /// frame (up to 8, 0: none).
    std::array<std::atomic<u64>, 8> dump_images{};
    std::array<std::atomic<u64>, 8> dump_images_size{}; ///< (width << 32) | height, 0: any
    // Frame x-ray: images dumped after the n-th draw or dispatch of a dumped frame using the
    // shader (pixel or compute hash), optionally only the image of the given size.
    struct DumpAfter {
        std::atomic<u64> shader{};
        std::atomic<u64> address{};
        std::atomic<u32> width{};
        std::atomic<u32> height{};
        std::atomic<u32> count{};
    };
    std::array<DumpAfter, 8> dump_after{};
    /// A page the guest writes in this many consecutive frames (one write fault each) becomes
    /// hot: it is no longer write protected and is uploaded once per upload epoch instead.
    /// 0 disables hot pages.
    std::atomic<u32> hot_page_faults{0};
    /// Every this many frames, hot pages are write protected again to notice those the guest
    /// no longer writes (0: never).
    std::atomic<u32> hot_page_cooldown_frames{240};
    /// At a new upload epoch, a hot page whose content did not change since its last upload
    /// (64 bit hash) is not uploaded again.
    std::atomic<bool> hot_page_hash{true};
    /// GPU readback copies run on a second queue and wait only for the submission that wrote the
    /// data (when the GPU has a second queue). Slower on NVIDIA, where the queues share the GPU.
    std::atomic<bool> readback_queue{false};
    /// A small read only buffer bound again in the same command buffer and upload epoch, with no
    /// memory written by the emulator meanwhile, reuses its stream buffer copy.
    std::atomic<bool> stream_dedup{false};
    /// A small read only buffer whose pages are already up to date in the GPU copy of guest
    /// memory (uploaded and not written by the CPU since) is bound there instead of copied.
    std::atomic<bool> stream_static{false};
    /// stream_static only binds in place pages without write fault in this many frames (0: any
    /// clean page). Pages the guest rewrites often would make their next upload wait for the
    /// reads in place with a full pipeline barrier.
    std::atomic<u32> stream_static_frames{8};
    /// The guest frame end (SubmitDone) waits until the command processor is at most this many
    /// guest frames behind (0: no limit). Bounded wait.
    std::atomic<u32> max_gpu_lag_frames{0};
    /// GPU timestamps written by end of pipe commands advance this many times slower (1: real
    /// time), so the game measures shorter GPU frame times (dynamic quality scaling).
    std::atomic<u32> gpu_clock_div{1};
    /// While asynchronous compute work is queued, the graphics queue gives way to it every this
    /// many packets (0: only when it waits), as the PS4 runs both queues at the same time.
    std::atomic<u32> asc_yield_packets{0};
    /// Guest occlusion queries count the samples that really pass the depth test (Vulkan
    /// occlusion queries) instead of reporting every tested object as visible.
    std::atomic<bool> real_occlusion{false};
    /// Compute shaders of workgroups larger than a GCN wave get LDS barriers in their uniform
    /// parts (hosts with 32 wide subgroups split the waves the code expects in lockstep). Read
    /// when the emulator starts: changing it recompiles the compute shaders once.
    std::atomic<bool> lds_barriers_multi_wave{false};
    /// Compute workgroups spanning several host subgroups get a workgroup barrier after the
    /// buffer stores of their uniform loops that also load buffer memory: GCN waves exchange
    /// data through memory in lockstep (sorting passes within a wave), split host subgroups
    /// race. Read when the emulator starts: changing it recompiles the compute shaders once.
    std::atomic<bool> wave_memory_barriers{false};
    /// Any new non zero value logs every draw, dispatch and DMA of the next 2 guest frames, with
    /// the shaders, render targets and resources they use (frame "x-ray").
    std::atomic<u32> dump_frames{0};
    /// The Vulkan commands of the command processor are recorded in the command buffer by a
    /// thread of their own (from the next submission): the command processor no longer waits in
    /// the driver for each command.
    std::atomic<bool> threaded_recording{false};
    /// At each guest frame end, the guest waits until the command processor has processed the
    /// work submitted so far (bounded wait), as the PS4 GPU keeps up with the frame: GPU results
    /// the guest reads back during the next frame are produced by then. 1: compute queues only,
    /// 2: all queues. 0: off.
    std::atomic<u32> gpu_sync_frame_end{0};
    /// Buffer uploads protect their pages again and copy guest memory to staging memory on a
    /// worker thread instead of the command processor (the submission waits for it).
    std::atomic<bool> async_uploads{false};
    /// Retain and pre-touch bounded upload pools on memory-rich Infamous hosts.
    std::atomic<bool> staging_budget_auto{false};
    /// The recording thread waits for new commands this long (microseconds) before sleeping,
    /// so the command processor rarely has to wake it up with a system call (0: sleeps at once).
    std::atomic<u32> recorder_spin_us{0};
    std::atomic<bool> reg_dump_fast_empty{false};
    /// The profiler also walks the call stacks of the emulator threads: profiles then give the
    /// time of each function including what it calls (Perf inclusive / Perf path lines).
    std::atomic<bool> profile_stacks{false};
    /// Any new non zero value tests once, at the next buffer binding, whether the GPU can use
    /// guest memory in place (VK_EXT_external_memory_host import of its pages), and logs it.
    std::atomic<u32> probe_host_import{0};
    /// Read only buffer bindings found up to date are remembered with the modification versions
    /// of their memory regions: bound again while no guest write touched those regions, they
    /// skip the page tracking checks.
    std::atomic<bool> sync_memo{false};
    /// Shader stages bound again with the same resource descriptors (hash) reuse their last
    /// permutation instead of specializing again.
    std::atomic<bool> spec_memo{false};
    /// Render targets created without size hint take the size of the texture descriptors that
    /// sample them (shrunk once), so that sampling covers the rendered area, not the padding.
    std::atomic<bool> rt_size_learn{false};
    /// Non zero: the GPU clocks the guest reads through commands advance by exactly this many
    /// microseconds per guest frame (plus a microsecond per event, to stay monotonic), as on a
    /// console that holds its frame rate, instead of following the host time (gpu_clock_div).
    /// For games that adapt their detail to the measured GPU time.
    std::atomic<u32> gpu_clock_frame_us{0};
    /// Region summary: read only buffer bindings skip the page tracking words of regions
    /// (and whole ranges) without CPU modified pages, from lock free summaries.
    std::atomic<bool> region_summary{false};
    /// Texture binding memo: a texture descriptor bound again while the texture cache did not
    /// change reuses the image found for it, without searching the cache or locking it.
    std::atomic<bool> tex_memo{false};
    /// Upload worker also handles the ranges the GPU writes: their guest pages are copied and
    /// protected (against writes and reads) by the worker, before the submission.
    std::atomic<bool> async_written_uploads{false};
    /// Scout: a thread reads the graphics submissions ahead of the command processor and
    /// precomputes the shader stage lookups of the draws (AmdGpu::Scout).
    std::atomic<bool> scout{false};
    /// Pipelines, push constants and vertex inputs the command buffer already has (same as the
    /// last ones recorded in it) are not recorded again.
    std::atomic<bool> skip_redundant_binds{false};
    /// The code size and hash of a shader address are reused until the next submission or guest
    /// wait, instead of being read in guest memory for every stage of every draw.
    std::atomic<bool> shader_params_memo{false};
    /// Revalidate shader metadata across epochs and reuse exact specialization/upload inputs.
    /// Enabled automatically for tested CUSA00309; other games/regions remain opt-in.
    std::atomic<bool> runtime_lookup_memo{false};
    std::atomic<bool> command_buffer_sharps{false};
    std::atomic<bool> written_sync_fastpath{false};
    std::atomic<bool> image_sync_once{false};
    std::atomic<bool> compute_barrier_scope{false};
    /// Experimental producer checkpoint and selective page provenance; independent opt-ins.
    std::atomic<bool> readback_feedback_checkpoint{false};
    std::atomic<bool> readback_feedback_writers{false};
    std::atomic<bool> readback_word_load{false};
    std::atomic<bool> readback_word_prefetch{false};
    std::atomic<bool> readback_word_prefetch_bulk{false};
    std::atomic<bool> readback_word_page_cluster{false};
    /// O02 writer-footprint switch; default off. No Draft A/B / SetWriteTick semantics until O02_candidate.
    std::atomic<bool> readback_writer_footprint{false};
    /// Default off. Guest read faults download a full GPU-owned page when writers are done,
    /// instead of only the first 8 bytes of the fault (see PageManager + BufferCache).
    std::atomic<bool> readback_done_page{false};
    /// Default off. Small demand reads whose writers are already done share one readback-queue
    /// submit when several are queued on the command processor (see BufferCache::JoinDoneBatch).
    std::atomic<bool> readback_done_batch{false};
    /// Default off. A direct VS+PS draw reuses the previous pipeline when the key inputs and
    /// specialization words match, after the flat user-data table is refreshed.
    std::atomic<bool> pipeline_flat_reuse{false};
    /// Default off. A second transition of an image already waiting in this batch, to the same
    /// layout and the same subresource range, widens that barrier instead of submitting it.
    std::atomic<bool> pending_image_merge{false};
    /// Only exact module-proven GDS counter footprints; descriptors/queue ownership unchanged.
    std::atomic<bool> gds_counter_scope{false};
    /// Draws without vertices and dispatches without workgroups are left out before their
    /// pipeline and resources are looked up.
    std::atomic<bool> skip_empty_draws{false};
    /// Logical processors the emulator runs on (hexadecimal mask, 0: all), applied while the
    /// game runs: to keep its threads on one die of a two die CPU, the one with the larger L3.
    std::atomic<u64> cpu_affinity{0};
    /// With scout: the stage lookups the scout resolved completely are taken as is by the
    /// command processor (no shader header, program, flattening, memo or attribute check).
    std::atomic<bool> scout_fast{false};
    /// A draw with the key of the draw before reuses its pipeline without hashing the key.
    std::atomic<bool> pipeline_key_memo{false};
    /// The memo entries of the resource lookups of a draw (texture, stream copy and sync memos)
    /// are prefetched before they are read: a draw ahead from the scout's entries (which also
    /// give the texture memo keys), else just before the bindings of each shader stage.
    std::atomic<bool> bind_prefetch{false};
    /// Logical processors of the emulator threads translating the graphics commands (command
    /// processor, scout, recorder, upload worker), hexadecimal mask, 0: those of the process.
    std::atomic<u64> gpu_threads_affinity{0};
    /// Logical processors of the other threads of the emulator (game threads...), hexadecimal
    /// mask, 0: those of the process.
    std::atomic<u64> other_threads_affinity{0};
    /// A render or depth target slot with the registers (and size hint) of the draw before
    /// keeps its image while the texture cache does not change: no description built from the
    /// registers, no search, no lock.
    std::atomic<bool> rt_memo{false};
    /// The page protections decided under a region lock (guest write faults, uploads of the
    /// command processor) are applied once the region lock is released, their pages staying
    /// locked: the system calls no longer hold up the other threads using the region.
    std::atomic<bool> late_protect{false};
    /// Page protections of different threads run at the same time (the address space lock is
    /// shared by protections, exclusive only for mappings), instead of one at a time.
    std::atomic<bool> parallel_protect{false};
    /// Priority of the threads translating the graphics commands (command processor, scout,
    /// recorder, upload worker): 0 unchanged, 1 above normal, 2 highest.
    std::atomic<u32> gpu_threads_priority{0};
    /// GPU timestamps (diagnostics): 1 around each submission of the command processor (GPU busy
    /// time, submissions in flight, those carrying readbacks), 2 also around each compute
    /// dispatch. 3 samples one in 32 graphics draw commands per shader; estimates are
    /// diagnostic rankings, not uninstrumented frame timings.
    std::atomic<u32> gpu_profile{0};
    /// Measuring-only compute filter; zero preserves full diagnostic coverage. Hex shader hash.
    std::atomic<u64> gpu_profile_compute_hash{0};
    /// Optional lifetime limit across compute hashes; zero retains full diagnostic coverage.
    std::atomic<u32> gpu_profile_compute_limit{0};
    /// Optional draw filter and per-profiler-lifetime sample budget. Both zero in full/baseline.
    std::atomic<u64> gpu_profile_draw_hash{0};
    std::atomic<u32> gpu_profile_draw_limit{0};
    std::atomic<u32> gpu_profile_dense_draw_start{0};
    std::atomic<u64> gpu_profile_dense_after_hash{0};
    /// Startup-only bounded asynchronous CPU path trace, enabled explicitly by the launcher.
    std::atomic<bool> path_trace{false};
    /// Default-off FeedbackLinkSample instrument (M2-A). Never enable from ordinary run.bat.
    std::atomic<bool> feedback_link_sample{false};
    /// readback_relaxed_sites: code of the game (offsets of 256 byte blocks of its executable, as
    /// the readback site report shows them) whose reads of GPU written memory do not wait for
    /// the GPU. The read gets guest memory as it is (data of the previous download, a frame or
    /// two old), the download of the new data goes on and lands in guest memory once the GPU is
    /// done, unless the guest or the GPU changed the page meanwhile. relaxed_all: every read.
    static constexpr u32 MaxRelaxedSites = 8;
    std::array<std::atomic<u64>, MaxRelaxedSites> relaxed_sites{};
    std::atomic<u32> num_relaxed_sites{0};
    std::atomic<bool> relaxed_all{false};
    /// The compute work of the guest's asynchronous compute queues runs on a GPU queue of its
    /// own, alongside the graphics work, as on the PS4 (dispatches reading or writing images
    /// stay on the graphics queue). Dependencies between the queues are tracked per 256 KB of
    /// guest memory and waited for with semaphores.
    std::atomic<bool> asc_queue{false};
    /// Experimental: allow the independent compute scheduler to use its own CPU recorder.
    /// Per-session mode still obeys threaded_recording; default and ordinary baseline stay off.
    /// Performance reports in the log: the per second counters line, slow frames, the CPU usage
    /// of the emulator threads and their profiles (perf_tuning.ini perf_log = 1). Off by default.
    std::atomic<bool> perf_log{false};
};

/// gpu_threads_affinity value chosen by the emulator: on CPUs whose L3 caches differ in size
/// (a Ryzen with 3D V-Cache on one of its dies), the threads translating the graphics commands
/// run on the cores of the largest L3 (one logical processor per core, the first core left to
/// the other threads); elsewhere they are not pinned.
constexpr u64 AffinityAuto = ~0ULL;

inline Tuning& GetTuning() {
    static Tuning tuning{};
    return tuning;
}

// Process-lifetime coverage in lightweight trials (perf_log can stay off). Updated only
// inside an explicitly enabled feedback candidate, not on ordinary baseline operations.
struct FeedbackActivity {
    std::atomic<u64> checkpoint_attempts{}, checkpoint_submits{};
    std::atomic<u64> writer_hits{}, writer_fallbacks{}, writer_reductions{};
    std::atomic<u64> word_attempts{}, word_served{}, word_fallbacks{};
    std::atomic<u64> word_bulk_queued{};
    std::atomic<u64> word_cluster_served{};
    std::atomic<u64> written_sync_skips{};
    std::atomic<u64> image_sync_queries_skipped{}, image_sync_copies_skipped{};
};
inline FeedbackActivity& GetFeedbackActivity() {
    static FeedbackActivity activity{};
    return activity;
}

/// Frame x-ray in progress (Tuning::dump_frames): caches log what they do.
inline std::atomic<bool>& FrameDumpActive() {
    static std::atomic<bool> active{false};
    return active;
}

/// Guest frames submitted (SubmitDone), for clocks locked to the frame (Tuning::gpu_clock_frame_us).
inline std::atomic<u64>& GuestFrameCounter() {
    static std::atomic<u64> counter{0};
    return counter;
}

inline std::atomic<u32>& GpuThreadCpu() {
    static std::atomic<u32> cpu{~0U};
    return cpu;
}

inline void Add(Counter counter, u64 value = 1) {
    if (IsLightweightReceipt(counter)) {
        LightweightReceipt(counter).fetch_add(value, std::memory_order_relaxed);
        return;
    }
    // These totals are only consumed by OnFlip's diagnostics. Ordinary rendering must not
    // allocate a per-thread counter block or update it for every draw, bind and page fault.
    if (!GetTuning().perf_log.load(std::memory_order_relaxed)) {
        return;
    }
    bool shared;
    auto& slot = LocalCounters(shared)->values[counter];
    if (shared) [[unlikely]] {
        slot.fetch_add(value, std::memory_order_relaxed);
        return;
    }
    // Single writer: a plain addition (the reporter reads the whole value atomically).
    slot.store(slot.load(std::memory_order_relaxed) + value, std::memory_order_relaxed);
}

inline u64 NowNs() {
    return static_cast<u64>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                std::chrono::steady_clock::now().time_since_epoch())
                                .count());
}

inline u32 CurrentCpu() {
#ifdef _WIN32
    return static_cast<u32>(GetCurrentProcessorNumber());
#else
    const int cpu = sched_getcpu();
    return cpu < 0 ? ~0U : static_cast<u32>(cpu);
#endif
}

/// Counts one event and the time spent in the enclosing scope.
class ScopedTimer {
public:
    ScopedTimer(Counter count_counter_, Counter ns_counter_)
        : count_counter{count_counter_}, ns_counter{ns_counter_},
          enabled{GetTuning().perf_log.load(std::memory_order_relaxed)},
          start{enabled ? NowNs() : 0} {}
    ~ScopedTimer() {
        if (enabled) {
            Add(count_counter);
            Add(ns_counter, NowNs() - start);
        }
    }
    ScopedTimer(const ScopedTimer&) = delete;
    ScopedTimer& operator=(const ScopedTimer&) = delete;

private:
    Counter count_counter;
    Counter ns_counter;
    bool enabled;
    u64 start;
};

/// Extra cold-path diagnostics incur no clock queries during ordinary performance runs.
class DiagnosticTimer {
public:
    DiagnosticTimer(Counter count, Counter time)
        : count{count}, time{time}, enabled{GetTuning().perf_log.load(std::memory_order_relaxed)},
          start{enabled ? NowNs() : 0} {}
    ~DiagnosticTimer() {
        if (enabled) {
            Add(count);
            Add(time, NowNs() - start);
        }
    }

private:
    Counter count, time;
    bool enabled;
    u64 start;
};

/// Frames slower than this (below 20 fps) are reported individually.
constexpr double SlowFrameMs = 50.0;
constexpr u32 MaxSlowFramesPerSecond = 10;

/// Called by the presenter for every presented guest frame. Not thread safe, single caller.
inline void OnFlip(float draws_per_frame, float dispatches_per_frame) {
    if (!GetTuning().perf_log.load(std::memory_order_relaxed)) {
        return;
    }
    struct Reporter {
        u64 last_flip{};
        u64 window_start{};
        u64 frames{};
        double frame_ms_sum{};
        double frame_ms_max{};
        u32 frames_over_33{};
        u32 frames_over_50{};
        u32 slow_logged{};
        u64 flip_index{};
        std::array<u64, CounterCount> totals{};
        std::array<u64, CounterCount> last_seen{};
    };
    static Reporter r;

    const u64 now = NowNs();
    // Events since the previous flip: the counters only grow, the difference is this frame's.
    std::array<u64, CounterCount> frame{};
    for (u32 i = 0; i < CounterCount; ++i) {
        const u64 total = Total(static_cast<Counter>(i));
        frame[i] = total - r.last_seen[i];
        r.last_seen[i] = total;
    }
    ++r.flip_index;
    if (r.last_flip == 0) {
        r.last_flip = now;
        r.window_start = now;
        return;
    }

    const double frame_ms = static_cast<double>(now - r.last_flip) / 1e6;
    r.last_flip = now;
    ++r.frames;
    r.frame_ms_sum += frame_ms;
    r.frame_ms_max = std::max(r.frame_ms_max, frame_ms);
    r.frames_over_33 += frame_ms > 33.4 ? 1 : 0;
    r.frames_over_50 += frame_ms > SlowFrameMs ? 1 : 0;
    for (u32 i = 0; i < CounterCount; ++i) {
        r.totals[i] += frame[i];
    }

    const auto ms = [](u64 ns) { return static_cast<double>(ns) / 1e6; };
    const auto mb = [](u64 bytes) { return static_cast<double>(bytes) / (1024.0 * 1024.0); };

    if (frame_ms > SlowFrameMs && r.slow_logged < MaxSlowFramesPerSecond) {
        ++r.slow_logged;
        LOG_WARNING(
            Debug,
            "Perf slow frame #{}: {:.1f} ms | shaders {} ({:.1f} ms) pipelines {} ({:.1f} "
            "ms compile, {:.1f} ms stall, {} skipped) | gpu waits {} ({:.1f} ms) | "
            "readbacks R{} W{} D{} ({:.1f} ms stalled: queue {:.1f} ms, gpu sync {:.1f} "
            "ms, {:.2f} MB, async {} waiting {:.1f} ms) | faults R{} W{} | protect "
            "{} ({:.1f} ms) | buffer uploads {} ({:.2f} MB, {:.1f} ms) | image refresh {} "
            "({:.2f} MB, {:.1f} ms) new images {} | gpu thread work {:.1f} ms spin {:.1f} "
            "ms | file reads {} ({:.2f} MB, {:.1f} ms IO, {:.1f} ms prepare, {:.1f} ms copy) "
            "| staging allocations {} ({:.1f} ms) | upload protect {:.1f} ms copy {:.1f} ms "
            "| compute compile: queued {} deferred binds {} wait {} ({:.1f} ms) queue {:.1f} ms",
            r.flip_index, frame_ms, frame[ShaderCompiles], ms(frame[ShaderCompileNs]),
            frame[PipelineCreates], ms(frame[PipelineCreateNs]), ms(frame[PipelineStallNs]),
            frame[PipelineSkips], frame[GpuWaits], ms(frame[GpuWaitNs]), frame[ReadbackReads],
            frame[ReadbackWrites], frame[ReadbackDiscards], ms(frame[ReadbackStallNs]),
            ms(frame[ReadbackQueueNs]), ms(frame[ReadbackSyncNs]), mb(frame[ReadbackBytes]),
            frame[ReadbackAsync], ms(frame[ReadbackAsyncWaitNs]), frame[FaultReads],
            frame[FaultWrites], frame[ProtectCalls], ms(frame[ProtectNs]), frame[BufferUploads],
            mb(frame[BufferUploadBytes]), ms(frame[BufferUploadNs]), frame[ImageRefreshes],
            mb(frame[ImageUploadBytes]), ms(frame[ImageRefreshNs]), frame[ImageCreates],
            ms(frame[GpuBusyNs]), ms(frame[GpuSpinNs]), frame[GuestFileReads],
            mb(frame[GuestFileBytes]), ms(frame[GuestFileReadNs]), ms(frame[GuestFilePrepareNs]),
            ms(frame[GuestFileCopyNs]), frame[StagingAllocations], ms(frame[StagingAllocationNs]),
            ms(frame[UploadProtectionNs]), ms(frame[UploadCopyNs]), frame[ComputeCompilesQueued],
            frame[ComputeBindsDeferred], frame[ComputeBindWaits], ms(frame[ComputeBindWaitNs]),
            ms(frame[ComputeCompileQueueWaitNs]));
    }

    const u64 window_ns = now - r.window_start;
    if (window_ns < 1'000'000'000ULL) {
        return;
    }
    const auto& t = r.totals;
    const double seconds = static_cast<double>(window_ns) / 1e9;
    const u32 gpu_cpu = GpuThreadCpu().load(std::memory_order_relaxed);
    const auto pct = [window_ns](u64 ns) {
        return 100.0 * static_cast<double>(ns) / static_cast<double>(window_ns);
    };
    LOG_INFO(Debug,
             "Perf: {:.1f} fps | frame avg {:.1f} ms max {:.1f} ms | >33ms {} >50ms {} | gpu "
             "thread work {:.0f}% spin {:.0f}% (cpu {}) | shaders {} ({:.0f} ms) pipelines {} "
             "({:.0f} ms compile, {:.0f} ms stall, {} skipped) | gpu waits {} ({:.0f} ms) | "
             "readbacks R{} W{} D{} ({:.0f} ms stalled: queue {:.0f} ms, gpu sync {:.0f} ms, "
             "{:.1f} MB, async {} waiting {:.0f} ms retried {}, prefetch {} flushes {} hits {}, "
             "discards blocked {}, queue {} flushes {}) | "
             "faults R{} W{} | protect {} "
             "({:.0f} ms) | hot pages +{} -{} hash skip {} upload {} changed {} | epochs {} (gfx {} "
             "asc {} "
             "wait {} sem {} rewind {}, skipped cp {} vo {}) host writes {} | stream {} ({:.1f} "
             "MB) reused {} ({:.1f} MB) clean {} arena {} (barrier avoided {}) | written skips {} | "
             "texture invalidate "
             "skips {} locked {} | buffer barriers {} (copies {}) | gpu lag {:.2f} frames (waited "
             "{:.0f} ms) | asc {} (start delay {:.2f} ms, busy {:.0f}%) gfx yields {} | occlusion "
             "{} (segments {} dropped {} emulated {} waits skipped {} read {} trivial {}) | memo sync {}/{} spec {}/{} tex {}/{} region skips {} | stage lookups {} ({:.0f} dwords avg) | scout submissions {} draws {} ({:.0f} ms) late {} hits {} stale {} misses {} behind {} desyncs {} | write merge snapshots {} (skipped {}) pages {} "
             "kept {} B guest {} B | recorder jobs {} commands {} syncs {} ({:.1f} ms) busy {:.0f}% "
             "wakes {} | upload worker jobs {} ({:.1f} MB, {} pages protected) busy {:.0f}% waited "
             "{:.1f} ms | "
             "buffer uploads {} ({:.1f} MB, "
             "{:.0f} "
             "ms) | image refresh {} ({:.1f} "
             "MB, {:.0f} ms) new images {} | image barriers {} calls {} fast {} memo {} dirty {} "
             "subresources {} "
             "emitted | "
             "binds left out: pipelines {}/{} constants {}/{} vertex inputs {}/{} "
             "descriptors {}/{} | shader params memo {}/{} | empty draws {} dispatches {} | "
             "scout fast {} | pipeline key memo {} | bind prefetch draws {} scout texture "
             "keys {} | draws with the context of the draw before {} with its pipeline {} "
             "stage regs {} flat {:.1f} ms select {:.1f} ms params {:.1f} ms program {:.1f} ms "
             "runtime {:.1f} ms match {:.1f} ms obtain gpu {:.1f} ms clean {:.1f} ms sync {:.1f} ms tex {:.1f} ms | "
             "rt memo {}/{} | late protects {} | readback producers done {} submitted {} "
             "queued {} current {} empty {}, queue reads {} fallbacks {} out of order {} | gpu busy "
             "{:.0f}% submissions {} ({:.2f} ms avg, in flight {:.1f} avg) with readbacks {} "
             "({:.2f} ms avg) compute {} ({:.1f} ms) | relaxed readbacks {} (pages refreshed {} "
             "left {}) | asc queue dispatches {} fallbacks {} submits {} waits gfx {} compute {} "
             "flushes {} first touches {} | draws/frame {:.0f} dispatches/frame {:.0f} | "
             "runtime memo: params revalidated {} scans {} checked {:.2f} MB selection {}/{} "
             "flat uploads {}/{} saved {:.2f} MB | compute compile: queued {} deferred binds {} "
             "wait {} ({:.1f} ms) queue {:.1f} ms",
             static_cast<double>(r.frames) / seconds,
             r.frames ? r.frame_ms_sum / static_cast<double>(r.frames) : 0.0, r.frame_ms_max,
             r.frames_over_33, r.frames_over_50, pct(t[GpuBusyNs]), pct(t[GpuSpinNs]),
             static_cast<s32>(gpu_cpu), t[ShaderCompiles], ms(t[ShaderCompileNs]),
             t[PipelineCreates], ms(t[PipelineCreateNs]), ms(t[PipelineStallNs]), t[PipelineSkips],
             t[GpuWaits], ms(t[GpuWaitNs]), t[ReadbackReads], t[ReadbackWrites],
             t[ReadbackDiscards], ms(t[ReadbackStallNs]), ms(t[ReadbackQueueNs]),
             ms(t[ReadbackSyncNs]), mb(t[ReadbackBytes]), t[ReadbackAsync],
             ms(t[ReadbackAsyncWaitNs]), t[ReadbackAsyncRetries], t[ReadbackPrefetches],
             t[ReadbackPrefetchFlushes], t[ReadbackPrefetchHits], t[ReadbackDiscardsBlocked],
             t[ReadbackQueueSubmits], t[ReadbackQueueFlushes],
             t[FaultReads], t[FaultWrites], t[ProtectCalls], ms(t[ProtectNs]),
             t[HotPagePromotions], t[HotPageDemotions], t[HotPageHashSkips],
             t[HotPageHashUploads], t[HotPageHashMismatches], t[UploadEpochs], t[EpochGfxSubmits],
             t[EpochAscSubmits],
             t[EpochCpuWaits], t[EpochSemaphoreWaits], t[EpochRewinds], t[EpochCpWaitsSkipped],
             t[EpochVoWaitsSkipped], t[HostWrites], t[StreamCopies], mb(t[StreamCopyBytes]),
             t[StreamReuses], mb(t[StreamReuseBytes]), t[StreamCleanCopies], t[StreamArenaBinds],
             t[StreamBarrierAvoided], t[WrittenRangeSkips], t[TexInvalidateSkips], t[TexInvalidateLocked],
             t[BufferBarrierFlushes], t[CopyBarrierFlushes],
             t[GpuLagSamples] ? static_cast<double>(t[GpuLagFrames]) /
                                    static_cast<double>(t[GpuLagSamples])
                              : 0.0,
             ms(t[GpuLagWaitNs]), t[AscStarts],
             t[AscStarts] ? ms(t[AscStartDelayNs]) / static_cast<double>(t[AscStarts]) : 0.0,
             pct(t[AscBusyNs]), t[GfxYields], t[OcclusionQueries], t[OcclusionSegments],
             t[OcclusionDropped], t[OcclusionEmulated], t[OcclusionWaitsSkipped],
             t[OcclusionWaitsRead], t[WaitsTrivial], t[SyncMemoHits], t[SyncMemoMisses],
             t[SpecMemoHits], t[SpecMemoMisses], t[TexMemoHits], t[TexMemoMisses],
             t[RegionSummarySkips], t[SpecCalls],
             t[SpecCalls] ? static_cast<double>(t[SpecFlatDwords]) / static_cast<double>(t[SpecCalls])
                          : 0.0,
             t[ScoutSubmissions], t[ScoutDraws], ms(t[ScoutBusyNs]), t[ScoutLate], t[ScoutHits],
             t[ScoutStale], t[ScoutMisses], t[ScoutBehind], t[ScoutDesyncs], t[MergeSnapshots],
             t[MergeSnapshotsSkipped], t[MergePages], t[MergeKeptBytes], t[MergeGuestBytes],
             t[RecorderJobs], t[RecorderCommands], t[RecorderSyncs], ms(t[RecorderSyncNs]),
             pct(t[RecorderBusyNs]), t[RecorderWakes], t[AsyncUploadJobs],
             mb(t[AsyncUploadBytes]), t[AsyncUploadPages], pct(t[AsyncUploadBusyNs]),
             ms(t[AsyncUploadWaitNs]), t[BufferUploads],
             mb(t[BufferUploadBytes]), ms(t[BufferUploadNs]), t[ImageRefreshes],
             mb(t[ImageUploadBytes]), ms(t[ImageRefreshNs]), t[ImageCreates], t[BarrierCalls],
             t[BarrierFastPath], t[BarrierMemoHit], t[BarrierDirtyPath], t[BarrierSubresources],
             t[BarriersEmitted], t[PipelineBindsSkipped], t[PipelineBinds],
             t[ConstantPushesSkipped], t[ConstantPushes], t[VertexInputSetsSkipped],
             t[VertexInputSets], t[DescriptorPushesSkipped], t[DescriptorPushes],
             t[ParamsMemoHits], t[ParamsMemoMisses], t[EmptyDraws], t[EmptyDispatches],
             t[ScoutFast], t[PipelineKeyMemoHits], t[PrefetchedDraws], t[ScoutTexKeys],
             t[DrawsSameContext], t[DrawsSamePipeline], t[DrawsSameStageRegs], ms(t[StageFlatNs]),
             ms(t[StageSelectNs]), ms(t[StageParamsNs]), ms(t[StageProgramNs]),              ms(t[StageRuntimeNs]),
             ms(t[StageMatchNs]), ms(t[ObtainGpuNs]),              ms(t[ObtainCleanNs]), ms(t[ObtainSyncNs]), ms(t[BindTexNs]),
             t[RtMemoHits],
             t[RtMemoMisses],
             t[LateProtects], t[ReadbackProducerDone], t[ReadbackProducerSubmitted],
             t[ReadbackProducerQueued], t[ReadbackProducerCurrent], t[ReadbackCpEmpty],
             t[ReadbackQueueReads],
             t[ReadbackQueueFallbacks], t[ReadbackOutOfOrder], pct(t[GpuProfileBusyNs]),
             t[GpuProfileSessions],
             t[GpuProfileSessions] ? ms(t[GpuProfileSessionNs]) /
                                         static_cast<double>(t[GpuProfileSessions])
                                   : 0.0,
             t[GpuProfileSessions] ? static_cast<double>(t[GpuProfileInFlight]) /
                                         static_cast<double>(t[GpuProfileSessions])
                                   : 0.0,
             t[GpuProfileReadbackSessions],
             t[GpuProfileReadbackSessions] ? ms(t[GpuProfileReadbackNs]) /
                                                 static_cast<double>(t[GpuProfileReadbackSessions])
                                           : 0.0,
             t[GpuProfileDispatches], ms(t[GpuProfileComputeNs]), t[ReadbackRelaxed],
             t[ReadbackRelaxedRefreshes], t[ReadbackRelaxedSkips], t[AscQueueDispatches],
             t[AscQueueFallbacks], t[ComputeQueueSubmits], t[CrossWaitsGraphics],
             t[CrossWaitsCompute], t[CrossQueueFlushes], t[CrossQueueFirstTouches],
             draws_per_frame, dispatches_per_frame, t[ParamsMemoRevalidated], t[ParamsHeaderScans],
             mb(t[ParamsValidationBytes]), t[SelectionMemoHits], t[SelectionMemoMisses],
             t[FlatbufMemoHits], t[FlatbufMemoMisses], mb(t[FlatbufMemoSavedBytes]),
             t[ComputeCompilesQueued], t[ComputeBindsDeferred], t[ComputeBindWaits],
             ms(t[ComputeBindWaitNs]), ms(t[ComputeCompileQueueWaitNs]));

    if (t[VertexBufferBinds] || t[IndexBufferBinds] || t[ReadbackDependencyChecks] ||
        t[RecorderQueueWaitNs] || t[WriterFootprintProven] || t[WriterFootprintFallbacks] ||
        t[WriterFootprintNarrowed]) {
        LOG_INFO(Debug,
                 "Perf V1: vertex binds skipped {}/{} index binds skipped {}/{} "
                 "readback dependencies: checked {} reduced {} fallback {} queue promotions {} "
                 "writer footprint: proven {} fallback {} narrowed {} "
                 "recorder backlog wait {:.1f} ms",
                 t[VertexBufferBindsSkipped], t[VertexBufferBinds], t[IndexBufferBindsSkipped],
                 t[IndexBufferBinds], t[ReadbackDependencyChecks], t[ReadbackDependenciesReduced],
                 t[ReadbackDependencyFallbacks], t[ReadbackQueuePromotions],
                 t[WriterFootprintProven], t[WriterFootprintFallbacks], t[WriterFootprintNarrowed],
                 ms(t[RecorderQueueWaitNs]));
    }

    if (t[ComputeWarmFirstUses] || t[ComputeColdFirstUses] || t[ComputeDriverCompiles] ||
        t[ComputePriorityJobs] || t[ReadbackPagePrefetches] || t[ReadbackPagePrefetchFinished] ||
        t[ReadbackCompletionRequests]) {
        LOG_INFO(Debug,
                 "Perf V2: compute first lookups warm {} cold {} new programs {} variants {} "
                 "priority jobs {} runtime jobs {} queue {:.1f} ms driver {} / {:.1f} ms "
                 "translate {} / {:.1f} ms; page prefetches {} copied {:.3f} MiB "
                 "fault joins {} finished {}; completion requests {} queue {:.1f} ms",
                 t[ComputeWarmFirstUses], t[ComputeColdFirstUses], t[ComputeNewPrograms],
                 t[ComputeNewPermutations], t[ComputePriorityJobs], t[ComputeRuntimeCompileJobs],
                 ms(t[ComputeRuntimeQueueNs]), t[ComputeDriverCompiles],
                 ms(t[ComputeDriverCompileNs]),
                 t[ComputeShaderCompiles], ms(t[ComputeShaderCompileNs]),
                 t[ReadbackPagePrefetches], mb(t[ReadbackPagePrefetchBytes]),
                 t[ReadbackPagePrefetchHits], t[ReadbackPagePrefetchFinished],
                 t[ReadbackCompletionRequests], ms(t[ReadbackCompletionQueueNs]));
    }

    if (t[FeedbackCheckpointAttempts] || t[FeedbackWriterHits] || t[FeedbackWriterFallbacks]) {
        LOG_INFO(Debug, "Perf feedback: checkpoint attempts {} submits {} writer hits {} fallback {} reduced {}",
                 t[FeedbackCheckpointAttempts], t[FeedbackCheckpointSubmits],
                 t[FeedbackWriterHits], t[FeedbackWriterFallbacks], t[FeedbackWriterReductions]);
    }
    if (t[ReadbackDonePageFaults] || t[ReadbackDonePageExpands]) {
        LOG_INFO(Debug, "Perf readback_done_page: faults {} expands {}",
                 t[ReadbackDonePageFaults], t[ReadbackDonePageExpands]);
    }
    if (t[ReadbackDoneBatchJoins] || t[ReadbackDoneBatchGroups]) {
        LOG_INFO(Debug, "Perf readback_done_batch: joins {} groups {}",
                 t[ReadbackDoneBatchJoins], t[ReadbackDoneBatchGroups]);
    }
    if (t[CommandSharpsDecoded] || t[CommandSharpsReused] || t[CommandSharpsFallback]) {
        LOG_INFO(Debug, "Perf sharps: decoded {} reused {} fallback {}",
                 t[CommandSharpsDecoded], t[CommandSharpsReused], t[CommandSharpsFallback]);
    }
    if (t[ComputeBarriersNarrowed] || t[ComputeBarriersFallback]) {
        LOG_INFO(Debug, "Perf compute barriers: narrowed {} fallback {}",
                 t[ComputeBarriersNarrowed], t[ComputeBarriersFallback]);
    }
    const u64 last_flip = r.last_flip;
    const u64 flip_index = r.flip_index;
    const auto last_seen = r.last_seen;
    r = Reporter{};
    r.last_flip = last_flip;
    r.window_start = now;
    r.flip_index = flip_index;
    r.last_seen = last_seen;
}

} // namespace Common::Perf
