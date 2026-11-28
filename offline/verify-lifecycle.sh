#!/usr/bin/env bash
set -euo pipefail
elf=$(realpath -e -- "${1:?supply the archived stock application ELF}")
firmware=
if [[ $# -ge 2 ]]; then
    firmware=$(realpath -e -- "$2")
fi
cd "$(dirname "$0")/.."
python_bin=${REPLAY_PYTHON:-python3}
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
sha256sum --quiet --check evidence/lifecycle/inputs.sha256
"$python_bin" -B offline/qualification/check_startup_child.py "$elf"
"$python_bin" -B offline/qualification/check_platform_provider.py "$elf"
"$python_bin" -B offline/qualification/check_dhcp_clock.py "$elf"
"$python_bin" -B offline/qualification/check_vsp_fyi.py "$elf"
"$python_bin" -B offline/qualification/check_initial_stack.py "$elf" > "$scratch/initial-stack.json"
diff -u evidence/lifecycle/initial-stack.json "$scratch/initial-stack.json"
if [[ -n $firmware ]]; then
    "$python_bin" -B offline/qualification/verify_processor_query.py "$firmware"
    "$python_bin" -B offline/qualification/check_network_startup.py "$firmware" "$elf" --through-health > "$scratch/network-startup.ndjson"
    cmp evidence/lifecycle/network-startup.ndjson "$scratch/network-startup.ndjson"
    echo "Matched HEALTH's TCP/IP retry control and first native platform request"
    "$python_bin" -B offline/qualification/check_network_startup.py "$firmware" "$elf" --explore-ilo-service > "$scratch/health-ilo-service.ndjson"
    cmp evidence/lifecycle/health-ilo-service.ndjson "$scratch/health-ilo-service.ndjson"
    echo "Matched HEALTH's semaphore registrations and iLOService retry under the exploratory resume model"
    # Compare native PHY discovery and MAC initialization under independent board inputs.
    for variant in absent phy eeprom phy-eeprom; do
        "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" "$variant" > "$scratch/kernel-network-$variant.ndjson"
        cmp "evidence/lifecycle/kernel-network-$variant.ndjson" "$scratch/kernel-network-$variant.ndjson"
        echo "Matched early kernel network initialization with $variant"
    done
    "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" eeprom --through-publication > "$scratch/kernel-network-publication.ndjson"
    cmp evidence/lifecycle/kernel-network-publication.ndjson "$scratch/kernel-network-publication.ndjson"
    echo "Matched native InetServer startup and TCP/IP client service registration"
    "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" eeprom --through-application > "$scratch/kernel-network-application.ndjson"
    gzip -dc evidence/lifecycle/kernel-network-application.ndjson.gz | cmp - "$scratch/kernel-network-application.ndjson"
    echo "Matched continuous network boot through HEALTH's first native PJFS request and server worker creation"
    "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" eeprom --through-pjfs > "$scratch/kernel-network-pjfs.ndjson"
    gzip -dc evidence/lifecycle/kernel-network-pjfs.ndjson.gz | cmp - "$scratch/kernel-network-pjfs.ndjson"
    echo "Matched continuous network boot through all three native PJFS startup reply batches"
    "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" eeprom --through-health-network > "$scratch/kernel-network-health-libc.ndjson"
    gzip -dc evidence/lifecycle/kernel-network-health-libc.ndjson.gz | cmp - "$scratch/kernel-network-health-libc.ndjson"
    echo "Matched the platform task's board lookups and HEALTH's native platform wait"
    "$python_bin" -B offline/qualification/check_kernel_network_boot.py "$firmware" eeprom \
        --through-health-network --svcsilo-board-word 0 > "$scratch/kernel-network-platform-registers.ndjson"
    gzip -dc evidence/lifecycle/kernel-network-platform-registers.ndjson.gz | cmp - "$scratch/kernel-network-platform-registers.ndjson"
    echo "Matched the exploratory platform register reads, endpoint publication, and listener handoff"
    for variant in unbacked zero ff; do
        args=(--prepare-regions --iterate --elf-source --board-mib 128 --translation-tables --copy-stacks
            --boot-clocks --publish-request --startup-stage linked-devices)
        case $variant in
            zero) args+=(--network-sram-fill 0) ;;
            ff) args+=(--network-sram-fill 255) ;;
        esac
        "$python_bin" -B offline/qualification/check_root_boot.py "$firmware" "$elf" "${args[@]}" --trace "$scratch/linked-devices-$variant.ndjson"
        cmp "evidence/lifecycle/linked-devices-$variant.ndjson" "$scratch/linked-devices-$variant.ndjson"
    done
    "$python_bin" -B offline/qualification/check_root_boot.py "$firmware" "$elf" --trace "$scratch/root-boot.ndjson"
    cmp evidence/lifecycle/root-boot.ndjson "$scratch/root-boot.ndjson"
    "$python_bin" -B offline/qualification/check_root_boot.py "$firmware" "$elf" --prepare-regions --trace "$scratch/root-prepared.ndjson"
    cmp evidence/lifecycle/root-prepared.ndjson "$scratch/root-prepared.ndjson"
    "$python_bin" -B offline/qualification/check_root_boot.py "$firmware" "$elf" --prepare-regions --elf-source --trace "$scratch/root-elf-source.ndjson"
    cmp evidence/lifecycle/root-elf-source.ndjson "$scratch/root-elf-source.ndjson"
    for variant in static 64 128 translation tasks boot-clocks dispatch-request bind-companions activate-initial schedule-root root-handoff root-heap manager-console manager-dispatch manager-resume root-timer-wait timer-stepped timer-delayed timer-repeated board-zero board-pattern board-outer board-kernel board-resource bank-empty bank-copy image-buffer scan-receive scan-endpoint fan-sleep fan-epoch fan-create fan-region-child fan-platform fan-reload fan-path fan-broker manager-load; do
        args=(--prepare-regions --iterate)
        case $variant in
            dispatch-request|bind-companions|activate-initial|schedule-root|root-handoff|root-heap|manager-console|manager-dispatch|manager-resume|root-timer-wait|timer-stepped|timer-delayed|timer-repeated|board-zero|board-pattern|board-outer|board-kernel|board-resource|bank-empty|bank-copy|image-buffer|scan-receive|scan-endpoint|fan-sleep|fan-epoch|fan-create|fan-region-child|fan-platform|fan-reload|fan-path|fan-broker|manager-load)
                args+=(--elf-source --board-mib 128 --translation-tables --copy-stacks --boot-clocks --publish-request)
                if [[ $variant != dispatch-request ]]; then
                    args+=(--startup-stage "$variant")
                fi
                ;;
            boot-clocks) args+=(--elf-source --board-mib 128 --translation-tables --copy-stacks --boot-clocks) ;;
            tasks) args+=(--elf-source --board-mib 128 --translation-tables --copy-stacks) ;;
            translation) args+=(--elf-source --board-mib 128 --translation-tables) ;;
            static) ;;
            *) args+=(--elf-source --board-mib "$variant") ;;
        esac
        "$python_bin" -B offline/qualification/check_root_boot.py "$firmware" "$elf" "${args[@]}" --trace "$scratch/partition-$variant.ndjson"
        cmp "evidence/lifecycle/partition-$variant.ndjson" "$scratch/partition-$variant.ndjson"
    done
    "$python_bin" -B offline/qualification/check_pjfs_loader.py "$elf" "$firmware"
    "$python_bin" -B offline/qualification/check_pjfs_pair.py "$elf" "$firmware" "$scratch/provider" > "$scratch/provider.json"
    diff -u evidence/lifecycle/pjfs-provider.json "$scratch/provider.json"
    diff -u evidence/lifecycle/worker-creation.json "$scratch/provider/worker-creation.json"
    diff -u evidence/lifecycle/pjfs-initial.json "$scratch/provider/pjfs-initial.json"
    for trace_name in {pjfs,kernel}-pool-{1,2,2-high,3-high,2-paged,empty-pjfs-layout,15-pjfs-layout} {pjfs,kernel}-mapped-{arm926,arm1176} {pjfs,kernel}-{missing,registered,owned}-sram {pjfs,kernel}-launch-{127-absent,255-absent,255-path} {pjfs,kernel}-initial-{7,8,attribute-0,attribute-7,self-bound} {pjfs,broker,consumer}-{269,274,280,301} {pjfs,kernel}-worker-{absent,path,provider-path}; do
        gzip -dc "evidence/lifecycle/$trace_name.ndjson.gz" > "$scratch/expected.ndjson"
        gzip -dc "$scratch/provider/$trace_name.ndjson.gz" | cmp - "$scratch/expected.ndjson"
    done
    "$python_bin" -B offline/qualification/check_child_frame.py "$elf" "$firmware" "$scratch/frame" > "$scratch/frame.json"
    diff -u evidence/lifecycle/accepted-frame.json "$scratch/frame.json"
    gzip -dc evidence/lifecycle/accepted-frame.ndjson.gz > "$scratch/frame-reference.ndjson"
    gzip -dc "$scratch/frame/frame-events.ndjson.gz" | cmp - "$scratch/frame-reference.ndjson"
    echo "Matched stock child frame submission"
    "$python_bin" -B offline/qualification/check_child_frame.py "$elf" "$firmware" "$scratch/frame" --companion > "$scratch/companion.json"
    diff -u evidence/lifecycle/companion.json "$scratch/companion.json"
    for path in linked missing child-selected; do
        gzip -dc "evidence/lifecycle/companion-$path.ndjson.gz" > "$scratch/expected.ndjson"
        gzip -dc "$scratch/frame/companion-$path.ndjson.gz" | cmp - "$scratch/expected.ndjson"
    done
    for path in parent-alternate message-127 message-255 message-exhausted growth-127 growth-255 regions-{0,7}-{127,255} service-unbound service-unavailable retry-clock-unset retry-clock-armed; do
        gzip -dc "evidence/lifecycle/$path.ndjson.gz" > "$scratch/expected.ndjson"
        gzip -dc "$scratch/frame/$path.ndjson.gz" | cmp - "$scratch/expected.ndjson"
    done
    echo "Matched parent and child scheduling paths and the missing companion control"
fi
for scenario in startup startup-error startup-tags startup-cpu startup-region-accepted startup-region-error startup-clocks startup-file-absent startup-child startup-transfer startup-name startup-name-absent startup-priority-127 startup-priority-255 startup-timer startup-first-packet startup-boot-stack constructor sync-child workers fault scheduled scheduled-fault scheduled-fault-late receive-idle receive-message receive-late-message; do
    mode=$scenario
    args=()
    if [[ $scenario == fault ]]; then
        mode=workers
        args=(--fault)
    fi
    if [[ $scenario == scheduled* ]]; then
        mode=workers
        args=(--sleep-schedule)
        if [[ $scenario == scheduled-fault* ]]; then args+=(--fault); fi
        if [[ $scenario == scheduled-fault-late ]]; then args+=(--fan-phase-ms 1000); fi
    fi
    if [[ $scenario == receive-* ]]; then
        mode=workers
        args=(--sleep-schedule --fault --receive-schedule "${scenario#receive-}")
    fi
    trace=(peripheral)
    if [[ $mode != workers ]]; then
        trace=(instruction task kernel)
    fi
    for repeat in 1 2; do
        target="$scratch/$scenario-$repeat"
        "$python_bin" -B offline/qualification/health_lifecycle.py "$mode" "${args[@]}" --trace "${trace[@]}" --elf "$elf" --out "$target"
        if [[ $mode != workers ]]; then
            gzip -dc "evidence/lifecycle/$scenario.ndjson.gz" | cmp - "$target/events.ndjson"
        fi
        diff -u "evidence/lifecycle/$scenario.json" "$target/summary.json"
    done
    cmp "$scratch/$scenario-1/events.ndjson" "$scratch/$scenario-2/events.ndjson"
    echo "Matched $scenario"
done
