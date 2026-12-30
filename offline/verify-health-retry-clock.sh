#!/usr/bin/env bash
# Supply the stock reference separately. Work only on a temporary copy of the emulator.
set -euo pipefail
firmware=$(realpath -e -- "${1:?supply the stock firmware.bin}")
if [[ $(sha256sum < "$firmware" | cut -d ' ' -f1) != 17d8fd850806f8bd6bc288920e3e9d5e88ae3df9dde88bb0cc3e1dccee59fbb9 ]]; then
    echo 'Expected the archived stock CP046020 firmware.bin' >&2
    exit 1
fi
unset PYTHONOPTIMIZE
platform_record=false
reload=false
fan_volume=false
volume_events=false
volume_wake=false
volume_retries=false
volume_stack=false
volume_naming=false
volume_sntp=false
volume_smif=false
volume_chif=false
volume_interface=false
volume_peci=false
volume_timeout=false
volume_fan=false
volume_retry=false
volume_i2c=false
volume_service=false
volume_return=false
volume_discovery=false
events=false
publication=false
delivery=false
event_return=false
network_wait=false
peer_queue=false
eeprom_retry=false
split_retries=false
stack_poll=false
log_open=false
log_queue=false
adr=false
listener_budget=false
if [[ ${2:-} == --through-listener-budget ]]; then
    listener_budget=true
    set -- "$1" --through-listener-clock
fi
worker_trials=false
if [[ ${2:-} == --trial-network-client ]]; then
    worker_trials=true
    set -- "$1" --through-network-client
fi
if [[ ${2:-} == --trial-snmp-log ]]; then
    worker_trials=true
    set -- "$1" --through-snmp-log
fi
if [[ ${2:-} == --trial-power-wake ]]; then
    worker_trials=true
    set -- "$1" --through-power-wake
fi
fan_sleep_trials=false
if [[ ${2:-} == --trial-fan-sleep ]]; then
    fan_sleep_trials=true
    worker_trials=true
    set -- "$1" --through-power-registration
fi
power_registration=false
if [[ ${2:-} == --through-power-registration ]]; then
    power_registration=true
    set -- "$1" --through-power-api
fi
power_api=false
if [[ ${2:-} == --through-power-api ]]; then
    power_api=true
    set -- "$1" --through-power-monitor
fi
power_monitor=false
if [[ ${2:-} == --trial-power-monitor ]]; then
    worker_trials=true
    set -- "$1" --through-power-monitor
fi
if [[ ${2:-} == --through-power-monitor ]]; then
    power_monitor=true
    set -- "$1" --through-power-wake
fi
export REPLAY_POWER_GPIO_BYTE=0
if [[ ${2:-} == --through-power-wake-high ]]; then
    export REPLAY_POWER_GPIO_BYTE=255
    set -- "$1" --through-power-wake
fi
power_wake=false
if [[ ${2:-} == --through-power-wake ]]; then
    power_wake=true
    set -- "$1" --through-snmp-log
fi
snmp_log=false
if [[ ${2:-} == --through-snmp-log ]]; then
    snmp_log=true
    set -- "$1" --through-network-client
fi
network_client=false
if [[ ${2:-} == --through-network-client ]]; then
    network_client=true
    set -- "$1" --through-beacon-retry
fi
beacon_retry=false
if [[ ${2:-} == --through-beacon-retry ]]; then
    beacon_retry=true
    set -- "$1" --through-beacon-start
fi
beacon_start=false
if [[ ${2:-} == --through-beacon-start ]]; then
    beacon_start=true
    set -- "$1" --through-dvc-buffer
fi
dvc_buffer=false
if [[ ${2:-} == --through-dvc-buffer ]]; then
    dvc_buffer=true
    set -- "$1" --through-engine-grid
fi
engine_clock=false
case ${2:-} in
    --through-engine-frozen|--through-engine-half|--through-engine-grid)
        engine_clock=${2##*-}
        case $engine_clock in
            frozen) export REPLAY_ENGINE_US=0 ;;
            half) export REPLAY_ENGINE_US=500 ;;
            grid) export REPLAY_ENGINE_US=1000 ;;
        esac
        set -- "$1" --through-engine-service ;;
esac
engine_service=false
if [[ ${2:-} == --through-engine-service ]]; then
    engine_service=true
    set -- "$1" --through-usb-repoll
fi
usb_repoll=false
if [[ ${2:-} == --through-usb-repoll ]]; then
    usb_repoll=true
    set -- "$1" --through-busy-grid
fi
busy_worker=false
case ${2:-} in
    --through-busy-frozen|--through-busy-tick|--through-busy-grid)
        busy_worker=true
        export REPLAY_BUSY_WORKER=${2##*-}
        set -- "$1" --through-listener-peer ;;
esac
listener_peer=false
if [[ ${2:-} == --through-listener-peer ]]; then
    listener_peer=true
    set -- "$1" --through-listener-workers
fi
listener_workers=false
if [[ ${2:-} == --through-listener-workers ]]; then
    listener_workers=true
    set -- "$1" --through-listener-clock
fi
listener_clock=false
if [[ ${2:-} == --through-listener-clock || ${2:-} == --through-listener-frozen ]]; then
    listener_clock=true
    export REPLAY_LISTENER_CLOCK=tick
    if [[ $listener_budget == true ]]; then export REPLAY_LISTENER_CLOCK=budget; fi
    if [[ $2 == --through-listener-frozen ]]; then export REPLAY_LISTENER_CLOCK=frozen; fi
    set -- "$1" --through-console-workers
fi
console_workers=false
if [[ ${2:-} == --through-console-workers ]]; then
    console_workers=true
    set -- "$1" --through-console-start
fi
console_start=false
if [[ ${2:-} == --through-console-start ]]; then
    console_start=true
    set -- "$1" --through-ers-services
fi
ers_services=false
if [[ ${2:-} == --through-ers-services ]]; then
    ers_services=true
    set -- "$1" --through-ers-readback
fi
ers_readback=false
if [[ ${2:-} == --through-ers-readback ]]; then
    ers_readback=true
    set -- "$1" --through-ers-storage
fi
ers_storage=false
if [[ ${2:-} == --through-ers-storage ]]; then
    ers_storage=true
    set -- "$1" --through-discovery
fi
discovery=false
if [[ ${2:-} == --through-discovery ]]; then
    discovery=true
    set -- "$1" --through-media-poll-wait
fi
media_poll=false
if [[ ${2:-} == --through-media-poll-clear || ${2:-} == --through-media-poll-wait ]]; then
    media_poll=true
    export REPLAY_MEDIA_POLL=${2##*-}
    set -- "$1" --through-media-resume
fi
media_resume=false
if [[ ${2:-} == --through-media-resume || ${2:-} == --through-media-resume-alt ]]; then
    media_resume=true
    export REPLAY_USB_DIAGNOSTIC=zero
    if [[ $2 == --through-media-resume-alt ]]; then export REPLAY_USB_DIAGNOSTIC=alt; fi
    set -- "$1" --through-task-monitor
fi
task_monitor=false
if [[ ${2:-} == --through-task-monitor ]]; then
    task_monitor=true
    set -- "$1" --through-service-post
fi
service_post=false
if [[ ${2:-} == --through-service-post ]]; then
    service_post=true
    set -- "$1" --through-dvi-services
fi
dvi_services=false
if [[ ${2:-} == --through-dvi-services ]]; then
    dvi_services=true
    set -- "$1" --through-fan-rearm
fi
fan_rearm=false
if [[ ${2:-} == --through-fan-rearm ]]; then
    fan_rearm=true
    set -- "$1" --through-usb-keyboard
fi
usb_keyboard=false
if [[ ${2:-} == --through-usb-keyboard ]]; then
    usb_keyboard=true
    set -- "$1" --through-usb-listener
fi
usb_listener=false
if [[ ${2:-} == --through-usb-listener ]]; then
    usb_listener=true
    set -- "$1" --through-power-delay
fi
power_delay=false
if [[ ${2:-} == --through-power-delay ]]; then
    power_delay=true
    set -- "$1" --through-uhci-power
fi
uhci_power=false
if [[ ${2:-} == --through-uhci-power ]]; then
    uhci_power=true
    set -- "$1" --through-power-gpio
fi
power_gpio=false
if [[ ${2:-} == --through-power-gpio ]]; then
    power_gpio=true
    set -- "$1" --through-power-host
fi
power_host=false
if [[ ${2:-} == --through-power-host ]]; then
    power_host=true
    set -- "$1" --through-ip-return
fi
ip_return=false
if [[ ${2:-} == --through-ip-return ]]; then
    ip_return=true
    set -- "$1" --through-board-wait
fi
board_wait=false
if [[ ${2:-} == --through-board-wait ]]; then
    board_wait=true
    set -- "$1" --through-provider-config
fi
provider_config=false
if [[ ${2:-} == --through-provider-config ]]; then
    provider_config=true
    set -- "$1" --through-second-log
fi
second_log=false
if [[ ${2:-} == --through-second-log ]]; then
    second_log=true
    set -- "$1" --through-media
fi
media=false
case ${2:-} in
    --through-media|--through-media-set)
        media=true
        export REPLAY_MEDIA=clear
        if [[ $2 == --through-media-set ]]; then export REPLAY_MEDIA=set; fi
        set -- "$1" --through-perstat ;;
esac
perstat=false
case ${2:-} in
    --through-perstat|--through-perstat-high)
        perstat=true
        export REPLAY_PERSTAT=zero
        if [[ $2 == --through-perstat-high ]]; then export REPLAY_PERSTAT=high; fi
        set -- "$1" --through-host-monitors ;;
esac
host_monitors=false
if [[ ${2:-} == --through-host-monitors ]]; then
    host_monitors=true
    set -- "$1" --through-host-service
fi
host_service=false
if [[ ${2:-} == --through-host-service ]]; then
    host_service=true
    set -- "$1" --through-ilo-client
fi
ilo_client=false
if [[ ${2:-} == --through-ilo-client ]]; then
    ilo_client=true
    set -- "$1" --through-ilo-endpoint
fi
ilo_endpoint=false
if [[ ${2:-} == --through-ilo-endpoint ]]; then
    ilo_endpoint=true
    set -- "$1" --through-ilo-call
fi
ilo_call=false
if [[ ${2:-} == --through-ilo-call ]]; then
    ilo_call=true
    set -- "$1" --through-eeprom-sync
fi
eeprom_sync=false
if [[ ${2:-} == --through-eeprom-sync ]]; then
    eeprom_sync=true
    set -- "$1" --through-eeprom-return
fi
eeprom_return=false
if [[ ${2:-} == --through-eeprom-return ]]; then
    eeprom_return=true
    set -- "$1" --through-ers-wait
fi
ers_wait=false
if [[ ${2:-} == --through-ers-wait ]]; then
    ers_wait=true
    set -- "$1" --through-client-timers
fi
client_timers=false
if [[ ${2:-} == --through-client-timers ]]; then
    client_timers=true
    set -- "$1" --through-dhcp6-client
fi
dhcp6_client=false
if [[ ${2:-} == --through-dhcp6-client ]]; then
    dhcp6_client=true
    set -- "$1" --through-worker-delays
fi
worker_delays=false
if [[ ${2:-} == --through-worker-delays ]]; then
    worker_delays=true
    set -- "$1" --through-eeprom-cycles
fi
eeprom_cycles=false
if [[ ${2:-} == --through-eeprom-cycles ]]; then
    eeprom_cycles=true
    set -- "$1" --through-eeprom-queue
fi
eeprom_queue=false
if [[ ${2:-} == --through-eeprom-queue ]]; then
    eeprom_queue=true
    set -- "$1" --through-fan-retry
fi
fan_retry=false
if [[ ${2:-} == --through-fan-retry ]]; then
    fan_retry=true
    set -- "$1" --through-fan-startup
fi
fan_startup=false
if [[ ${2:-} == --through-fan-startup ]]; then
    fan_startup=true
    set -- "$1" --through-thermal-workers
fi
thermal_workers=false
if [[ ${2:-} == --through-thermal-workers ]]; then
    thermal_workers=true
    set -- "$1" --through-peci-domains
fi
peci_domains=false
if [[ ${2:-} == --through-peci-domains ]]; then
    peci_domains=true
    set -- "$1" --through-peci-timeout
fi
peci_timeout=false
if [[ ${2:-} == --through-peci-timeout ]]; then
    peci_timeout=true
    set -- "$1" --through-peci-wait
fi
peci_wait=false
if [[ ${2:-} == --through-peci-wait ]]; then
    peci_wait=true
    set -- "$1" --through-peci-clients
fi
peci_clients=false
if [[ ${2:-} == --through-peci-clients ]]; then
    peci_clients=true
    set -- "$1" --through-peci-start
fi
peci_start=false
if [[ ${2:-} == --through-peci-start ]]; then
    peci_start=true
    set -- "$1" --through-gpio-scan
fi
gpio_scan=false
if [[ ${2:-} == --through-gpio-scan ]]; then
    gpio_scan=true
    set -- "$1" --through-gpio-second
fi
gpio_second=false
if [[ ${2:-} == --through-gpio-second ]]; then
    gpio_second=true
    set -- "$1" --through-gpio-peer
fi
gpio_peer=false
if [[ ${2:-} == --through-gpio-peer ]]; then
    gpio_peer=true
    set -- "$1" --through-gpio-reply
fi
gpio_reply=false
if [[ ${2:-} == --through-gpio-reply ]]; then
    gpio_reply=true
    set -- "$1" --through-gpio-index
fi
gpio_index=false
if [[ ${2:-} == --through-gpio-index ]]; then
    gpio_index=true
    set -- "$1" --through-gpio-queue
fi
gpio_queue=false
if [[ ${2:-} == --through-gpio-queue ]]; then
    gpio_queue=true
    set -- "$1" --through-health-interface
fi
health_interface=false
if [[ ${2:-} == --through-health-interface ]]; then
    health_interface=true
    set -- "$1" --through-smif-transfer
fi
smif_transfer=false
if [[ ${2:-} == --through-smif-transfer ]]; then
    smif_transfer=true
    set -- "$1" --through-chif-whea
fi
whea=false
if [[ ${2:-} == --through-chif-whea ]]; then
    whea=true
    set -- "$1" --through-chif-handler
fi
handler=false
if [[ ${2:-} == --through-chif-handler ]]; then
    handler=true
    set -- "$1" --through-chif-logging
fi
chif_log=false
if [[ ${2:-} == --through-chif-logging ]]; then
    chif_log=true
    set -- "$1" --through-smif-start
fi
smif_start=false
if [[ ${2:-} == --through-smif-start ]]; then
    smif_start=true
    set -- "$1" --through-sntp-start
fi
sntp_start=false
if [[ ${2:-} == --through-sntp-start ]]; then
    sntp_start=true
    set -- "$1" --through-stack-naming
fi
stack_naming=false
if [[ ${2:-} == --through-stack-naming ]]; then
    stack_naming=true
    set -- "$1" --through-health-rom-reply
fi
rom_reply=false
if [[ ${2:-} == --through-health-rom-reply ]]; then
    rom_reply=true
    set -- "$1" --through-health-adr
fi
if [[ ${2:-} == --through-health-adr ]]; then
    adr=true
    set -- "$1" --through-health-log-queue
fi
if [[ ${2:-} == --through-health-log-queue ]]; then
    log_queue=true
    set -- "$1" --through-health-log-open
fi
if [[ ${2:-} == --through-health-log-open ]]; then
    log_open=true
    set -- "$1" --through-health-stack-poll
fi
if [[ ${2:-} == --through-health-stack-poll ]]; then
    stack_poll=true
    set -- "$1" --through-health-split-retries
fi
if [[ ${2:-} == --through-health-split-retries ]]; then
    split_retries=true
    set -- "$1" --through-health-eeprom-retry
fi
if [[ ${2:-} == --through-health-eeprom-retry ]]; then
    eeprom_retry=true
    set -- "$1" --through-health-peer-queue
fi
if [[ ${2:-} == --through-health-peer-queue ]]; then
    peer_queue=true
    set -- "$1" --through-health-network-wait
fi
if [[ ${2:-} == --through-health-network-wait ]]; then
    network_wait=true
    set -- "$1" --through-health-event-return
fi
if [[ ${2:-} == --through-volume-service ]]; then
    volume_service=true
    set -- "$1" --through-volume-return
fi
if [[ ${2:-} == --through-volume-return ]]; then
    volume_return=true
    set -- "$1" --through-volume-discovery
fi
if [[ ${2:-} == --through-volume-discovery ]]; then
    volume_discovery=true
    set -- "$1" --through-volume-i2c
fi
if [[ ${2:-} == --through-volume-i2c ]]; then
    volume_i2c=true
    set -- "$1" --through-volume-retry
fi
if [[ ${2:-} == --through-volume-retry ]]; then
    volume_retry=true
    set -- "$1" --through-volume-fan
fi
if [[ ${2:-} == --through-volume-fan ]]; then
    volume_fan=true
    set -- "$1" --through-volume-timeout
fi
if [[ ${2:-} == --through-volume-timeout ]]; then
    volume_timeout=true
    set -- "$1" --through-volume-peci
fi
if [[ ${2:-} == --through-volume-peci ]]; then
    volume_peci=true
    set -- "$1" --through-volume-interface
fi
if [[ ${2:-} == --through-volume-interface ]]; then
    volume_interface=true
    set -- "$1" --through-volume-chif
fi
if [[ ${2:-} == --through-volume-chif ]]; then
    volume_chif=true
    set -- "$1" --through-volume-smif
fi
if [[ ${2:-} == --through-volume-smif ]]; then
    volume_smif=true
    set -- "$1" --through-volume-sntp
fi
if [[ ${2:-} == --through-volume-sntp ]]; then
    volume_sntp=true
    set -- "$1" --through-volume-naming
fi
if [[ ${2:-} == --through-volume-naming ]]; then
    volume_naming=true
    set -- "$1" --through-volume-stack
fi
if [[ ${2:-} == --through-volume-stack ]]; then
    volume_stack=true
    set -- "$1" --through-volume-retries
fi
if [[ ${2:-} == --through-volume-retries ]]; then
    volume_retries=true
    set -- "$1" --through-volume-wake
fi
if [[ ${2:-} == --through-volume-wake ]]; then
    volume_wake=true
    set -- "$1" --through-volume-events
fi
if [[ ${2:-} == --through-volume-events ]]; then
    volume_events=true
    set -- "$1" --through-health-event-return
fi
if [[ ${2:-} == --through-health-event-return ]]; then
    event_return=true
    set -- "$1" --through-event-delivery
fi
if [[ ${2:-} == --through-event-delivery ]]; then
    delivery=true
    set -- "$1" --through-event-publication
fi
if [[ ${2:-} == --through-event-publication ]]; then
    publication=true
    set -- "$1" --through-health-events
fi
if [[ ${2:-} == --through-health-events ]]; then
    events=true
    set -- "$1" --through-health-reload
fi
if [[ ${2:-} == --through-fan-volume ]]; then
    fan_volume=true
    set -- "$1" --through-health-reload
fi
if [[ ${2:-} == --through-health-reload ]]; then
    reload=true
    set -- "$1" --through-health-platform
fi
if [[ ${2:-} == --through-health-platform ]]; then
    platform_record=true
    export REPLAY_RTC_BIT24=0
    set -- "$1" --through-provider-rtc
fi
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if [[ -f reference-source.tar.gz ]]; then
    tar xzf reference-source.tar.gz -C "$scratch"
else
    tar xOf holoshed-post-publication-replay.tar.gz reference-source.tar.gz | tar xz -C "$scratch"
fi
probes=(
    blackbox-reply-replay blackbox-reply-progress blackbox-count-store blackbox-next-pair
    health-send-descriptor blackbox-local-descriptor health-payload-pages health-delivery
    health-return-transfer health-reply-wake post-health-wake-peer uefi-descriptor-transfer
    uefi-store-target uefi-next-row uefi-full-table uefi-delivery health-post-wake
    health-repeat-delivery uefi-return health-persistent-exchanges health-message-content
    health-longer-window health-cold-readings health-cold-semaphores
    health-cold-timer health-retry-clock
)
limit=320
third_mode=exact
checkpoint=${2:-}
provider_mode_requested=$checkpoint
provider_tasks=false
provider_i2c=false
provider_receive=false
receive_mode=exact
provider_clients=false
provider_queue=false
provider_syslog=false
provider_usb=false
if [[ $checkpoint == --through-provider-usb || $checkpoint == --through-provider-rtc ]]; then
    provider_usb=true
fi
if [[ $checkpoint == --through-provider-syslog || $provider_usb == true ]]; then
    provider_syslog=true
fi
if [[ $checkpoint == --through-provider-queue || $provider_syslog == true ]]; then
    provider_queue=true
fi
if [[ $checkpoint == --through-provider-clients || $provider_queue == true ]]; then
    provider_clients=true
    receive_mode=prefix
fi
if [[ $checkpoint == --through-provider-receive || $provider_clients == true ]]; then
    provider_receive=true
fi
if [[ $checkpoint == --through-provider-i2c || $provider_receive == true ]]; then
    provider_i2c=true
fi
if [[ $checkpoint == --through-provider-tasks || $provider_i2c == true ]]; then
    provider_tasks=true
    provider_mode_requested=--through-provider-directories
fi
if [[ $provider_mode_requested == --through-provider-directories ]]; then
    checkpoint=--through-third-directory
    third_mode=prefix
    limit=720
    if [[ $gpio_index == true || $volume_peci == true ]]; then
        limit=1200
    fi
fi
case $checkpoint in
    '') ;;
    --through-stackvas) probes+=(health-stackvas) ;;
    --through-provider-vfs) probes+=(health-stackvas health-provider-vfs) ;;
    --through-deferred-log) probes+=(health-stackvas health-provider-vfs health-deferred-log) ;;
    --through-idle-clock) probes+=(health-stackvas health-provider-vfs health-deferred-log health-idle-clock) ;;
    --through-third-directory|--through-third-directory-500us)
        probes+=(health-stackvas health-provider-vfs health-deferred-log health-idle-clock health-third-directory)
        export REPLAY_BUSY_GRID_US=1000
        if [[ $2 == --through-third-directory-500us ]]; then export REPLAY_BUSY_GRID_US=500; fi ;;
    *) echo 'Unknown replay checkpoint' >&2; exit 2 ;;
esac
if [[ $provider_mode_requested == --through-provider-directories ]]; then
    probes+=(health-provider-directories)
    cp offline/provider_progress.py "$scratch/offline/qualification/"
    "${REPLAY_PYTHON:-python3}" -B offline/test_provider_progress.py
fi
if [[ $provider_tasks == true ]]; then
    probes+=(health-provider-tasks)
    "${REPLAY_PYTHON:-python3}" -B offline/check_provider_lifecycle.py
    cp offline/{check_provider_tasks,provider_tasks}.py "$scratch/offline/qualification/"
fi
if [[ $provider_i2c == true ]]; then
    probes+=(health-provider-i2c)
    cp offline/{check_provider_i2c,provider_i2c}.py "$scratch/offline/qualification/"
fi
if [[ $provider_receive == true ]]; then
    probes+=(health-provider-receive)
    cp offline/provider_receive.py "$scratch/offline/qualification/"
fi
if [[ $provider_clients == true ]]; then
    probes+=(health-provider-clients)
    cp offline/provider_clients.py "$scratch/offline/qualification/"
fi
if [[ $provider_queue == true ]]; then
    probes+=(health-provider-queue)
    cp offline/provider_queue.py "$scratch/offline/qualification/"
fi
if [[ $provider_syslog == true ]]; then
    probes+=(health-provider-syslog)
    cp offline/provider_syslog.py "$scratch/offline/qualification/"
fi
if [[ $provider_usb == true ]]; then
    probes+=(health-provider-usb)
    cp offline/provider_usb.py "$scratch/offline/qualification/"
fi
if [[ ${2:-} == --through-provider-rtc ]]; then
    export REPLAY_RTC_BIT24=${REPLAY_RTC_BIT24-0}
    case $REPLAY_RTC_BIT24 in
        0|1) ;;
        *) echo 'REPLAY_RTC_BIT24 must be 0 or 1' >&2; exit 2 ;;
    esac
    probes+=(health-provider-rtc)
    cp offline/{health_route,provider_rtc}.py "$scratch/offline/qualification/"
fi
if [[ $platform_record == true ]]; then
    probes+=(health-platform-record)
    cp offline/platform_rpc.py "$scratch/offline/qualification/"
fi
if [[ $reload == true ]]; then
    probes+=(health-reload)
    cp offline/platform_data.py "$scratch/offline/qualification/"
    if [[ $fan_volume == true ]]; then
        probes+=(fan-volume)
        cp offline/fan_volume.py "$scratch/offline/qualification/"
        export PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline"
    fi
fi
if [[ $events == true ]]; then
    probes+=(health-events)
fi
if [[ $publication == true ]]; then
    probes+=(health-event-publication)
fi
if [[ $delivery == true ]]; then
    probes+=(health-event-delivery)
    cp offline/{pjfs_destination,provider_feeder}.py "$scratch/offline/qualification/"
fi
if [[ $event_return == true ]]; then
    probes+=(health-event-return)
    cp offline/nvdimm_inputs.py "$scratch/offline/qualification/"
    if [[ $volume_events == true ]]; then
        probes+=(volume-events)
        cp offline/fan_volume.py "$scratch/offline/qualification/"
        if [[ $volume_wake == true ]]; then
            probes+=(volume-wake)
            cp offline/volume_wake.py "$scratch/offline/qualification/"
        fi
        if [[ $volume_retries == true ]]; then
            probes+=(volume-retries)
            cp offline/{region_store,eeprom_reply}.py "$scratch/offline/qualification/"
        fi
        if [[ $volume_stack == true ]]; then
            probes+=(volume-stack)
            if [[ $volume_naming == true ]]; then
                probes+=(volume-naming)
                cp offline/{stack_naming,network_message}.py "$scratch/offline/qualification/"
                if [[ $volume_sntp == true ]]; then
                    probes+=(volume-sntp)
                    cp offline/{sntp_start,sntp_message}.py "$scratch/offline/qualification/"
                fi
                if [[ $volume_smif == true ]]; then
                    probes+=(volume-smif)
                    cp offline/{smif_start,smif_memory,chif_handler}.py "$scratch/offline/qualification/"
                fi
                if [[ $volume_chif == true ]]; then
                    probes+=(volume-chif)
                    if [[ $volume_interface == true ]]; then
                        probes+=(volume-interface)
                        if [[ $volume_peci == true ]]; then
                            probes+=(volume-peci)
                            cp offline/{gpio_index,gpio_reply,gpio_scan,peci_start,peci_clients,peci_wait}.py "$scratch/offline/qualification/"
                            if [[ $volume_timeout == true ]]; then
                                probes+=(volume-timeout)
                                cp offline/{peci_timeout,peci_notification}.py "$scratch/offline/qualification/"
                                if [[ $volume_fan == true ]]; then
                                    probes+=(volume-fan)
                                    cp offline/{fan_startup,peci_domains,peci_peers,thermal_workers}.py "$scratch/offline/qualification/"
                                    if [[ $volume_retry == true ]]; then
                                        probes+=(volume-retry)
                                        cp offline/{fan_retry,volume_retry}.py "$scratch/offline/qualification/"
                                        if [[ $volume_i2c == true ]]; then
                                            probes+=(volume-i2c)
                                            cp offline/eeprom_queue.py "$scratch/offline/qualification/"
                                            if [[ $volume_discovery == true ]]; then
                                                probes+=(volume-discovery)
                                                cp offline/{gpio_backlog,volume_discovery}.py "$scratch/offline/qualification/"
                                                if [[ $volume_return == true ]]; then
                                                    probes+=(volume-return)
                                                    cp offline/dhcp6_buffer.py "$scratch/offline/qualification/"
                                                    limit=2100
                                                    if [[ $volume_service == true ]]; then
                                                        probes+=(volume-service)
                                                        cp offline/{host_service,power_gpio,uhci_power,volume_posts}.py "$scratch/offline/qualification/"
                                                    fi
                                                fi
                                            fi
                                        fi
                                    fi
                                fi
                            fi
                        fi
                        cp offline/{health_interface,gpio_queue}.py "$scratch/offline/qualification/"
                    fi
                    cp offline/{chif_log,chif_transfer,chif_whea,smif_transfer}.py "$scratch/offline/qualification/"
                fi
            fi
            cp offline/{peer_buffer,provider_logs,adr_monitor,log_queue_client,rom_exchange}.py "$scratch/offline/qualification/"
        fi
        export PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline"
    fi
fi
if [[ $network_wait == true ]]; then
    probes+=(health-network-wait)
fi
if [[ $peer_queue == true ]]; then
    probes+=(health-peer-queue)
    cp offline/region_store.py "$scratch/offline/qualification/"
fi
if [[ $eeprom_retry == true ]]; then
    probes+=(health-eeprom-retry)
    cp offline/eeprom_reply.py "$scratch/offline/qualification/"
fi
if [[ $split_retries == true ]]; then
    probes+=(health-split-retries)
fi
if [[ $stack_poll == true ]]; then
    probes+=(health-stack-poll)
    cp offline/{peer_buffer,provider_logs}.py "$scratch/offline/qualification/"
fi
if [[ $log_open == true ]]; then
    probes+=(health-log-open)
fi
if [[ $log_queue == true ]]; then
    probes+=(health-log-queue)
fi
if [[ $adr == true ]]; then
    probes+=(health-adr)
    cp offline/adr_monitor.py "$scratch/offline/qualification/"
fi
if [[ $rom_reply == true ]]; then
    probes+=(health-rom-reply)
    cp offline/{log_queue_client,rom_exchange}.py "$scratch/offline/qualification/"
fi
if [[ $stack_naming == true ]]; then
    probes+=(stack-naming)
    cp offline/{stack_naming,network_message}.py "$scratch/offline/qualification/"
fi
if [[ $sntp_start == true ]]; then
    probes+=(sntp-start)
    cp offline/{sntp_start,sntp_message}.py "$scratch/offline/qualification/"
fi
if [[ $smif_start == true ]]; then
    probes+=(smif-start)
    cp offline/{smif_start,smif_memory}.py "$scratch/offline/qualification/"
fi
if [[ $chif_log == true ]]; then
    probes+=(chif-log)
    cp offline/chif_log.py "$scratch/offline/qualification/"
fi
if [[ $handler == true ]]; then
    probes+=(chif-handler)
    cp offline/{chif_handler,chif_transfer}.py "$scratch/offline/qualification/"
fi
if [[ $whea == true ]]; then
    probes+=(chif-whea)
    cp offline/chif_whea.py "$scratch/offline/qualification/"
fi
if [[ $smif_transfer == true ]]; then
    probes+=(smif-transfer)
    cp offline/smif_transfer.py "$scratch/offline/qualification/"
fi
if [[ $health_interface == true ]]; then
    probes+=(health-interface)
    cp offline/health_interface.py "$scratch/offline/qualification/"
fi
if [[ $gpio_queue == true ]]; then
    probes+=(gpio-queue)
    cp offline/gpio_queue.py "$scratch/offline/qualification/"
fi
if [[ $gpio_index == true ]]; then
    probes+=(gpio-index)
    cp offline/gpio_index.py "$scratch/offline/qualification/"
fi
if [[ $gpio_reply == true ]]; then
    probes+=(gpio-reply)
    cp offline/gpio_reply.py "$scratch/offline/qualification/"
fi
if [[ $gpio_peer == true ]]; then
    probes+=(gpio-peer)
fi
if [[ $gpio_second == true ]]; then
    probes+=(gpio-second)
fi
if [[ $gpio_scan == true ]]; then
    probes+=(gpio-scan)
    cp offline/gpio_scan.py "$scratch/offline/qualification/"
fi
if [[ $peci_start == true ]]; then
    probes+=(peci-start)
    cp offline/peci_start.py "$scratch/offline/qualification/"
fi
if [[ $peci_clients == true ]]; then
    probes+=(peci-clients)
    cp offline/peci_clients.py "$scratch/offline/qualification/"
fi
if [[ $peci_wait == true ]]; then
    probes+=(peci-wait)
    cp offline/peci_wait.py "$scratch/offline/qualification/"
fi
if [[ $peci_timeout == true ]]; then
    probes+=(peci-timeout)
    cp offline/peci_timeout.py "$scratch/offline/qualification/"
fi
if [[ $peci_domains == true ]]; then
    probes+=(peci-domains)
    cp offline/peci_domains.py offline/peci_peers.py "$scratch/offline/qualification/"
fi
if [[ $thermal_workers == true ]]; then
    probes+=(thermal-workers)
    cp offline/thermal_workers.py "$scratch/offline/qualification/"
fi
if [[ $fan_startup == true ]]; then
    probes+=(fan-startup)
    cp offline/fan_startup.py "$scratch/offline/qualification/"
fi
if [[ $fan_retry == true ]]; then
    probes+=(fan-retry)
    cp offline/fan_retry.py "$scratch/offline/qualification/"
fi
if [[ $eeprom_queue == true ]]; then
    probes+=(eeprom-queue eeprom-frames)
    cp offline/eeprom_queue.py "$scratch/offline/qualification/"
fi
if [[ $eeprom_cycles == true ]]; then
    probes+=(eeprom-cycles)
    cp offline/gpio_backlog.py "$scratch/offline/qualification/"
    limit=1800
fi
if [[ $worker_delays == true ]]; then
    probes+=(worker-delays)
fi
if [[ $dhcp6_client == true ]]; then
    probes+=(dhcp6-client)
    cp offline/dhcp6_buffer.py "$scratch/offline/qualification/"
fi
if [[ $client_timers == true ]]; then
    probes+=(client-timers)
fi
if [[ $ers_wait == true ]]; then
    probes+=(ers-wait)
fi
if [[ $eeprom_return == true ]]; then
    probes+=(eeprom-return)
fi
if [[ $eeprom_sync == true ]]; then
    probes+=(eeprom-sync)
fi
if [[ $ilo_call == true ]]; then
    probes+=(ilo-call)
fi
if [[ $ilo_endpoint == true ]]; then
    probes+=(ilo-endpoint)
fi
if [[ $ilo_client == true ]]; then
    probes+=(ilo-client)
fi
if [[ $host_service == true ]]; then
    probes+=(host-service)
    cp offline/host_service.py "$scratch/offline/qualification/"
fi
if [[ $host_monitors == true ]]; then
    probes+=(host-monitors)
fi
if [[ $perstat == true ]]; then
    probes+=(perstat)
    cp offline/perstat.py "$scratch/offline/qualification/"
fi
if [[ $media == true ]]; then
    probes+=(media-boot)
    cp offline/media_boot.py "$scratch/offline/qualification/"
fi
if [[ $second_log == true ]]; then
    probes+=(second-log)
    cp offline/second_log.py "$scratch/offline/qualification/"
fi
if [[ $provider_config == true ]]; then
    probes+=(provider-config)
fi
if [[ $board_wait == true ]]; then
    probes+=(board-wait)
    cp offline/board_wait.py "$scratch/offline/qualification/"
fi
if [[ $ip_return == true ]]; then
    probes+=(ip-return)
fi
if [[ $power_host == true ]]; then
    probes+=(power-host)
    cp offline/power_host.py "$scratch/offline/qualification/"
fi
if [[ $power_gpio == true ]]; then
    probes+=(power-gpio)
    cp offline/power_gpio.py "$scratch/offline/qualification/"
fi
if [[ $uhci_power == true ]]; then
    probes+=(uhci-power)
    cp offline/{uhci_power,exrom_transfer}.py "$scratch/offline/qualification/"
fi
if [[ $power_delay == true ]]; then
    probes+=(power-delay)
    cp offline/power_delay.py "$scratch/offline/qualification/"
fi
if [[ $usb_listener == true ]]; then
    probes+=(usb-listener)
    cp offline/usb_listener.py "$scratch/offline/qualification/"
fi
if [[ $usb_keyboard == true ]]; then
    probes+=(usb-keyboard)
fi
if [[ $fan_rearm == true ]]; then
    probes+=(fan-rearm)
    cp offline/usb_service.py "$scratch/offline/qualification/"
fi
if [[ $dvi_services == true ]]; then
    probes+=(dvi-services)
fi
if [[ $service_post == true ]]; then
    probes+=(service-post)
    cp offline/local_exchange.py "$scratch/offline/qualification/"
fi
if [[ $task_monitor == true ]]; then
    probes+=(task-monitor)
    cp offline/task_monitor.py "$scratch/offline/qualification/"
fi
if [[ $media_resume == true ]]; then
    probes+=(media-resume)
    cp offline/usb_diagnostic.py "$scratch/offline/qualification/"
fi
if [[ $media_poll == true ]]; then
    probes+=(media-poll)
    cp offline/media_poll.py "$scratch/offline/qualification/"
fi
if [[ $discovery == true ]]; then
    probes+=(discovery)
    cp offline/discovery_fill.py "$scratch/offline/qualification/"
fi
if [[ $ers_storage == true ]]; then
    probes+=(ers-storage)
fi
if [[ $ers_readback == true ]]; then
    cp offline/ers_command.py "$scratch/offline/qualification/"
    probes+=(ers-readback)
fi
if [[ $ers_services == true ]]; then
    probes+=(ers-services)
fi
if [[ $console_start == true ]]; then
    probes+=(console-start)
fi
if [[ $console_workers == true ]]; then
    cp offline/console_workers.py "$scratch/offline/qualification/"
    probes+=(console-workers)
fi
if [[ $listener_clock == true ]]; then
    probes+=(listener-clock)
fi
if [[ $listener_budget == true ]]; then
    probes+=(listener-budget)
fi
if [[ $listener_workers == true ]]; then
    probes+=(listener-workers)
fi
if [[ $listener_peer == true ]]; then
    probes+=(listener-peer)
fi
if [[ $busy_worker == true ]]; then
    probes+=(busy-worker)
    cp offline/busy_worker.py "$scratch/offline/qualification/"
fi
if [[ $usb_repoll == true ]]; then
    probes+=(usb-repoll)
    cp offline/usb_repoll.py "$scratch/offline/qualification/"
fi
if [[ $engine_service == true ]]; then
    probes+=(engine-service)
fi
if [[ $engine_clock != false ]]; then
    probes+=(engine-clock)
fi
if [[ $dvc_buffer == true ]]; then
    probes+=(dvc-buffer)
    cp offline/dvc_buffer.py "$scratch/offline/qualification/"
fi
if [[ $beacon_start == true ]]; then
    probes+=(beacon-start)
fi
if [[ $beacon_retry == true ]]; then
    probes+=(beacon-retry)
    cp offline/beacon_buffer.py "$scratch/offline/qualification/"
fi
if [[ $network_client == true ]]; then
    probes+=(network-client)
fi
if [[ $snmp_log == true ]]; then
    probes+=(snmp-log)
fi
if [[ $power_wake == true ]]; then
    probes+=(power-wake)
    cp offline/power_wake.py "$scratch/offline/qualification/"
fi
if [[ $power_monitor == true ]]; then
    probes+=(power-monitor)
    cp offline/power_monitor.py "$scratch/offline/qualification/"
fi
if [[ $power_api == true ]]; then
    probes+=(power-api)
fi
if [[ $power_registration == true ]]; then
    probes+=(power-registration)
fi
if [[ $worker_trials == true ]]; then
    if [[ $fan_sleep_trials == true ]]; then
        probes+=(fan-sleep-checkpoint)
    elif [[ $power_monitor == true ]]; then
        probes+=(monitor-trials)
    elif [[ $power_wake == true ]]; then
        probes+=(power-trials)
    elif [[ $snmp_log == true ]]; then
        probes+=(snmp-trials)
    else
        probes+=(worker-trials)
    fi
    cp offline/worker_trials.py "$scratch/offline/qualification/"
fi
for probe in "${probes[@]}"; do
    patch --quiet --fuzz=0 -d "$scratch" -p1 < "evidence/lifecycle/$probe.diff"
done
if [[ $worker_trials == true ]]; then
    echo "Exploratory replay only. Temporary files in $scratch will be removed on exit." >&2
    timeout --foreground 3600 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
        "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/cold.log"
    exit 0
fi
if [[ $volume_service == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_volume_posts
fi
if [[ $volume_discovery == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_volume_observer
    "${REPLAY_PYTHON:-python3}" -B offline/check_service_chain.py
fi
if [[ $volume_retry == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_volume_retry_queue
fi
if [[ $volume_timeout == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_peci_notification
fi
if [[ $health_interface == true || $volume_interface == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_health_interface "$firmware"
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_health_gpio "$firmware"
fi
if [[ $smif_transfer == true || $volume_chif == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_smif_transfer "$firmware"
fi
if [[ $whea == true || $volume_chif == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_chif_whea "$firmware"
fi
if [[ $handler == true || $volume_chif == true ]]; then
    handler_flags=()
    if [[ $volume_chif == true ]]; then
        handler_flags+=(--populated)
    fi
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_chif_handler "${handler_flags[@]}" "$firmware"
fi
if [[ $smif_start == true || $volume_smif == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_smif_start "$firmware"
fi
if [[ $sntp_start == true || $volume_sntp == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_sntp_start "$firmware"
fi
if [[ $network_client == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_network_pages
fi
if [[ $stack_naming == true || $volume_naming == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_stack_naming "$firmware"
fi
if [[ $rom_reply == true || $volume_stack == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_rom_exchange "$firmware"
fi
if [[ $adr == true || $volume_stack == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_adr_monitor "$firmware"
fi
if [[ $stack_poll == true || $volume_stack == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_provider_logs "$firmware"
fi
if [[ $delivery == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_event_buffers
fi
if [[ $peer_queue == true || $volume_retries == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_region_store "$firmware"
fi
if [[ ${2:-} == --through-provider-rtc ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_health_route.py "$firmware"
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_rtc_followup.py "$firmware"
    PYTHONPATH="$scratch/offline/qualification:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_provider_rtc
    "${REPLAY_PYTHON:-python3}" -B offline/check_provider_rtc_trace.py
fi
if [[ $provider_usb == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_provider_usb "$firmware"
fi
if [[ $provider_syslog == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B -m check_provider_syslog "$firmware"
fi
if [[ $provider_queue == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$PWD/offline" "${REPLAY_PYTHON:-python3}" -B -m check_provider_queue
fi
if [[ $provider_clients == true ]]; then
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_clients.py
fi
if [[ $provider_receive == true ]]; then
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_receive.py
fi
if [[ ${2:-} == --through-deferred-log || ${2:-} == --through-idle-clock || $checkpoint == --through-third-directory* ]]; then
    "${REPLAY_PYTHON:-python3}" -B "$scratch/offline/qualification/check_deferred_log.py"
fi
if [[ $provider_mode_requested == --through-provider-directories ]]; then
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_split_lookup.py
fi
if [[ $provider_tasks == true ]]; then
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_replies.py
fi
if [[ $provider_i2c == true ]]; then
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_i2c_transfer.py
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_i2c_lines.py "$firmware"
    PYTHONPATH="$scratch/offline/qualification" "${REPLAY_PYTHON:-python3}" -B offline/check_provider_i2c_lifecycle.py --kernel "$firmware"
fi
if [[ $peci_domains == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_domains.py "$firmware"
fi
if [[ $thermal_workers == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_thermal_workers.py "$firmware"
fi
if [[ $fan_startup == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_tables.py "$firmware"
fi
if [[ $fan_retry == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_service.py "$firmware"
fi
if [[ $eeprom_queue == true || $volume_discovery == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_poll.py "$firmware"
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_messaging_start.py "$firmware"
fi
if [[ $worker_delays == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_worker_delays.py "$firmware"
fi
if [[ $uhci_power == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_uhci_power.py "$firmware"
fi
if [[ $power_delay == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_sleep.py "$firmware"
fi
if [[ $media_resume == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_usb_diagnostic.py "$firmware"
fi
if [[ $media_poll == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_media_byte.py "$firmware"
fi
if [[ $discovery == true ]]; then
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_discovery_fill.py "$firmware"
fi
run_cold_schedule() {
    local log=$1
    timeout "$limit" "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
        "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$log" 2>&1 || {
        grep -E '^(VFS_CALL|VFS_RETURN|VFS_BUDGET|HEALTH_RETRY_REPLY|PROVIDER_NEXT_PATH|THIRD_PATH|DIRECTORY_HANDOFF) ' "$log" | tail -8 >&2 || true
        tail -100 "$log" | grep -E "^(MAPPING_CONTEXT|RDP_MAP_WITNESS|UNMAPPED_TASK) " | tail -3 | cut -c1-160 >&2 || true
        tail -12 "$log" | cut -c1-500 >&2
        exit 1
    }
}

log=$scratch/run.log
if [[ $volume_return == true ]]; then
    REPLAY_VOLUME_GPIO=indexed run_cold_schedule "$log"
    "${REPLAY_PYTHON:-python3}" -B offline/check_volume_return.py "$log"
    if [[ $volume_service == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_volume_service.py "$log"
    fi
elif [[ $volume_discovery == true ]]; then
    REPLAY_VOLUME_GPIO=zero run_cold_schedule "$log"
    REPLAY_VOLUME_GPIO=indexed run_cold_schedule "$scratch/indexed.log"
    "${REPLAY_PYTHON:-python3}" -B offline/check_volume_discovery.py "$log" "$scratch/indexed.log"
else
    run_cold_schedule "$log"
fi
if [[ $publication == true ]]; then
    if [[ $eeprom_queue == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_queue_trace.py "$log"
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_frames.py "$log"
        if [[ $eeprom_cycles == true ]]; then
            "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_cycles.py "$log"
        fi
    fi
    if [[ $worker_delays == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_worker_delays_trace.py "$log"
    fi
    if [[ $dhcp6_client == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_dhcp6_client_trace.py "$log"
    fi
    if [[ $client_timers == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_client_timers.py "$log"
    fi
    if [[ $ers_wait == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ers_wait.py "$log"
    fi
    if [[ $eeprom_return == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_return.py "$log"
    fi
    if [[ $eeprom_sync == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_sync.py "$log"
    fi
    if [[ $ilo_call == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ilo_call.py "$log"
    fi
    if [[ $ilo_endpoint == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ilo_endpoint.py "$log"
    fi
    if [[ $ilo_client == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ilo_client.py "$log"
    fi
    if [[ $host_service == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_host_service.py "$log"
    fi
    if [[ $host_monitors == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_host_monitors.py "$log"
        PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
            "${REPLAY_PYTHON:-python3}" -B offline/check_region_catalog.py "$firmware"
    fi
    if [[ $usb_repoll == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_usb_repoll.py "$log"
    fi
    if [[ $engine_service == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_engine_service.py "$log"
    fi
    if [[ $engine_clock != false ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_engine_clock.py "$engine_clock" "$log"
    fi
    if [[ $dvc_buffer == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_dvc_buffer.py "$log"
    fi
    if [[ $beacon_start == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_beacon_start.py "$log"
    fi
    if [[ $beacon_retry == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_beacon_retry.py "$log"
    fi
    if [[ $network_client == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_network_client.py "$log"
    fi
    if [[ $snmp_log == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_snmp_log.py "$log"
    fi
    if [[ $power_wake == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_wake.py "$log" "$REPLAY_POWER_GPIO_BYTE"
    fi
    if [[ $power_monitor == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_monitor_trace.py "$log"
    fi
    if [[ $power_api == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_api_trial.py --cold "$log"
    fi
    if [[ $power_registration == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_registration.py "$log"
    fi
    if [[ $busy_worker == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_busy_worker.py "$REPLAY_BUSY_WORKER" "$log"
    fi
    if [[ $listener_peer == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_listener_peer.py "$log"
    fi
    if [[ $listener_workers == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_listener_workers.py "$log"
    fi
    if [[ $listener_clock == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_listener_clock.py "$REPLAY_LISTENER_CLOCK" "$log"
    fi
    if [[ $console_workers == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_console_workers.py "$log"
    fi
    if [[ $console_start == true ]]; then
        PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
            "${REPLAY_PYTHON:-python3}" -B offline/check_console_byte.py "$firmware"
        "${REPLAY_PYTHON:-python3}" -B offline/check_console_start.py "$log"
    fi
    if [[ $ers_services == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ers_services.py "$log"
    fi
    if [[ $ers_readback == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ers_readback.py "$log"
    fi
    if [[ $ers_storage == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ers_storage.py "$log"
    fi
    if [[ $discovery == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_discovery.py "$log"
    fi
    if [[ $media_poll == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_media_poll.py "$log" "$REPLAY_MEDIA_POLL"
    fi
    if [[ $media_resume == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_media_resume.py "$log" "$REPLAY_USB_DIAGNOSTIC"
    fi
    if [[ $task_monitor == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_task_monitor.py "$log"
    fi
    if [[ $service_post == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_service_post.py "$log"
    fi
    if [[ $dvi_services == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_dvi_services.py "$log"
    fi
    if [[ $fan_rearm == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_rearm.py "$log"
    fi
    if [[ $usb_keyboard == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_usb_keyboard.py "$log"
    fi
    if [[ $usb_listener == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_usb_listener.py "$log"
    fi
    if [[ $power_delay == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_delay.py "$log"
    fi
    if [[ $uhci_power == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_uhci_trace.py "$log"
    fi
    if [[ $power_gpio == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_gpio.py "$log"
    fi
    if [[ $power_host == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_power_host.py "$log"
        "${REPLAY_PYTHON:-python3}" -B offline/check_host_replies.py "$log"
    fi
    if [[ $ip_return == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_ip_return.py "$log"
    fi
    if [[ $board_wait == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_board_wait.py "$log"
        PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
            "${REPLAY_PYTHON:-python3}" -B offline/check_board_word.py "$firmware"
    fi
    if [[ $provider_config == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_provider_config.py "$log"
    fi
    if [[ $second_log == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_second_log.py "$log"
    fi
    if [[ $media == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_media_boot.py "$log" "$REPLAY_MEDIA"
    fi
    if [[ $perstat == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_perstat.py "$log" "$REPLAY_PERSTAT"
        PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery" \
            "${REPLAY_PYTHON:-python3}" -B offline/check_media_selector.py "$firmware"
    fi
    if [[ $fan_retry == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_retry_trace.py "$log"
    fi
    if [[ $fan_startup == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_startup_trace.py "$log"
    fi
    if [[ $thermal_workers == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_thermal_workers_trace.py "$log"
    fi
    if [[ $peci_domains == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_domains_trace.py "$log"
    fi
    if [[ $peci_timeout == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_timeout_trace.py "$log"
    fi
    if [[ $peci_wait == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_wait_trace.py "$log"
    fi
    if [[ $peci_clients == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_clients_trace.py "$log"
    fi
    if [[ $peci_start == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peci_start_trace.py "$log"
    fi
    if [[ $gpio_scan == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_scan_trace.py "$log"
    fi
    if [[ $gpio_second == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_second_trace.py "$log"
    fi
    if [[ $gpio_peer == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_peer_trace.py "$log"
    fi
    if [[ $gpio_reply == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_reply_trace.py "$log"
    fi
    if [[ $gpio_index == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_index_trace.py "$log"
    fi
    if [[ $gpio_queue == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_gpio_queue_trace.py "$log"
    fi
    if [[ $health_interface == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_health_interface_trace.py "$log"
    fi
    if [[ $smif_transfer == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_smif_transfer_trace.py "$log"
    fi
    if [[ $whea == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_whea_trace.py "$log"
    fi
    if [[ $handler == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_handler_trace.py "$log"
    fi
    if [[ $chif_log == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_chif_log.py "$log"
    fi
    if [[ $smif_start == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_smif_trace.py "$log"
    fi
    if [[ $sntp_start == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_sntp_trace.py "$log"
    fi
    if [[ $stack_naming == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_stack_naming_trace.py "$log"
    fi
    if [[ $rom_reply == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_rom_trace.py "$log"
    elif [[ $adr == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_log_queue.py "$log" --through-adr
    elif [[ $log_queue == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_log_queue.py "$log"
    elif [[ $log_open == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_stack_poll.py "$log" --through-log-open
    elif [[ $stack_poll == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_stack_poll.py "$log"
    elif [[ $split_retries == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_split_retries.py "$log"
    elif [[ $eeprom_retry == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_eeprom_retry.py "$log"
    elif [[ $peer_queue == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_peer_queue.py "$log"
    elif [[ $network_wait == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_health_network_wait.py "$log"
    elif [[ $volume_events == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_volume.py "$log"
        if [[ $volume_naming == true ]]; then
            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_naming.py "$log"
            if [[ $volume_sntp == true ]]; then
                "${REPLAY_PYTHON:-python3}" -B offline/check_volume_sntp.py "$log"
            fi
            if [[ $volume_smif == true ]]; then
                "${REPLAY_PYTHON:-python3}" -B offline/check_volume_smif.py "$log"
            fi
            if [[ $volume_chif == true ]]; then
                "${REPLAY_PYTHON:-python3}" -B offline/check_volume_chif.py "$log"
                if [[ $volume_interface == true ]]; then
                    "${REPLAY_PYTHON:-python3}" -B offline/check_volume_interface.py "$log"
                    if [[ $volume_peci == true ]]; then
                        "${REPLAY_PYTHON:-python3}" -B offline/check_volume_peci.py "$log"
                        if [[ $volume_timeout == true ]]; then
                            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_timeout.py "$log"
                            if [[ $volume_fan == true ]]; then
                                "${REPLAY_PYTHON:-python3}" -B offline/check_volume_fan.py "$log"
                                if [[ $volume_retry == true ]]; then
                                    "${REPLAY_PYTHON:-python3}" -B offline/check_volume_retry.py "$log"
                                    if [[ $volume_i2c == true ]]; then
                                        "${REPLAY_PYTHON:-python3}" -B offline/check_volume_i2c.py "$log"
                                    fi
                                fi
                            fi
                        fi
                    fi
                fi
            fi
        elif [[ $volume_stack == true ]]; then
            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_stack.py "$log"
        elif [[ $volume_retries == true ]]; then
            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_retries.py "$log"
        elif [[ $volume_wake == true ]]; then
            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_wake.py "$log"
        else
            "${REPLAY_PYTHON:-python3}" -B offline/check_volume_events.py "$log"
        fi
    elif [[ $event_return == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_event_return.py "$log"
    elif [[ $delivery == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_event_delivery.py "$log"
    else
        "${REPLAY_PYTHON:-python3}" -B offline/check_event_publication.py "$log"
    fi
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_health_event_send.py "$firmware"
    exit 0
fi
if [[ $events == true ]]; then
    "${REPLAY_PYTHON:-python3}" -B offline/check_health_events.py "$log"
    exit 0
fi
if [[ $reload == true ]]; then
    "${REPLAY_PYTHON:-python3}" -B offline/check_reload_trace.py "$log"
    if [[ $fan_volume == true ]]; then
        "${REPLAY_PYTHON:-python3}" -B offline/check_fan_volume.py "$log"
        "${REPLAY_PYTHON:-python3}" -B offline/check_volume_reader.py "$firmware"
    fi
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_platform_data.py "$firmware"
    exit 0
fi
if [[ $platform_record == true ]]; then
    "${REPLAY_PYTHON:-python3}" -B offline/check_platform_trace.py "$log"
    PYTHONPATH="$scratch/offline/qualification:$scratch/offline/recovery:$PWD/offline" \
        "${REPLAY_PYTHON:-python3}" -B offline/check_platform_descriptor.py "$firmware"
    exit 0
fi
compare_trace() {
    grep -E "$1" "evidence/lifecycle/$2.log" > "$scratch/expected"
    grep -E "$1" "$log" > "$scratch/actual"
    if [[ ${3:-} == prefix ]]; then
        head -n "$(wc -l < "$scratch/expected")" "$scratch/actual" > "$scratch/prefix"
        diff -u "$scratch/expected" "$scratch/prefix"
    else
        diff -u "$scratch/expected" "$scratch/actual"
    fi
}
full_log=$log
if [[ ${2:-} == --through-provider-rtc ]]; then
    compare_trace '^RTC_DISPATCH ' "health-provider-rtc-$REPLAY_RTC_BIT24"
    compare_trace '^HEALTH_(ROUTE|SERVICE_ARGUMENTS|LOOKUP_FRAMES) ' health-fan-route
fi
if [[ $provider_usb == true ]]; then
    compare_trace '^USB_DISPATCH ' health-provider-usb
fi
if [[ $provider_syslog == true ]]; then
    compare_trace '^SYSLOG_DISPATCH ' health-provider-syslog
    # Keep earlier diagnostic comparisons exact even if new workers use the same services.
    awk '/^SYSLOG_DISPATCH / {exit} {print}' "$full_log" > "$scratch/through-queue"
    log=$scratch/through-queue
fi
compare_trace '^HEALTH_(MESSAGE|COPY_MATCH|REPEAT_DELIVERY|REPLY_WAKE|REPEAT_WAKE) ' health-longer-window
compare_trace '^HEALTH_(READINGS_INITIALIZED|MUTEX_REGISTERED|MUTEX_ACQUIRED) ' health-cold-semaphores
clock_pattern='^(COLD_RESOURCE|HEALTH_WAIT_TARGET|HEALTH_COLD_TIMER|BUSY_BOARD_CLOCK|BUSY_BOARD_RESULT|CLOCK_RELEASE|CLOCK_TRANSFER|HEALTH_RETRY_READY|HEALTH_RETRY_REPLY|RETRY_DISPATCH|REPLY_MAPPING|PJFS_BEFORE_REPOST) '
if [[ -n ${2:-} ]]; then
    compare_trace "$clock_pattern" health-retry-clock prefix
    mode=exact
    if [[ $2 != --through-stackvas ]]; then
        mode=prefix
        provider_mode=exact
        if [[ $2 == --through-deferred-log || $2 == --through-idle-clock || $checkpoint == --through-third-directory* ]]; then
            provider_mode=prefix
            deferred_mode=exact
            if [[ $2 == --through-idle-clock || $checkpoint == --through-third-directory* ]]; then
                deferred_mode=prefix
                idle_mode=exact
                if [[ $checkpoint == --through-third-directory* ]]; then
                    idle_mode=prefix
                    compare_trace '^(ISOLATED_POLL_BRANCH|PROVIDER_PATH|SAME_TASK_RESTART) ' health-third-directory "$third_mode"
                fi
                compare_trace '^(ISOLATED_PROVIDER_CALL|ISOLATED_PROVIDER_TASK|ISOLATED_PROVIDER_SERVICE|SENDER_RESUMED|SEPARATE_REPLY|GPIO_POLL_WAIT|VFS_CALL|PEER_TRANSFER|PEER_BOUNDARY|IDLE_CLOCK) ' health-idle-clock "$idle_mode"
            fi
            compare_trace '^(VFS_SECOND_WAIT|PROVIDER_TIMER_WAIT|DEFER_PAIR|DEFER_MAP|DEFER_END|DEFER_REPLY) ' health-deferred-log "$deferred_mode"
        fi
        compare_trace '^(VFS_BUDGET|VFS_CALL|VFS_RETURN|VFS_SECOND_WAIT|PROVIDER_PJFS_WAIT|HEALTH_RETRY_READY|SPLIT_WAIT|SEPARATE_HANDOFF|WAITER_RESUME|SVC_RESUME|FIXUP_READ|PLATFORM_PREEMPTED|REPLY_REBIND|QUEUE_REPLY|QUEUE_ALIAS|PMCI_SUSPEND|GUEST_PATH|STACKVAS_SPLIT_CONFIRMED|ISOLATED_DIRECTORY_CALL) ' health-provider-vfs "$provider_mode"
    fi
    compare_trace '^(STACKVAS_SEND|STACKVAS_HEADER|STACKVAS_HEADER_TAIL|STACKVAS_DELIVERY|PJFS_RECEIVE_RESUMED|PJFS_ACQUIRE|PJFS_NOTICE|QUEUE_REPLY|QUEUE_ALIAS|I2C_CHECK|HEALTH_RETRY_READY|HEALTH_RETRY_REPLY|COLD_RESOURCE|PENDING_DONE|REPLY_SWITCH) ' health-stackvas "$mode"
else
    compare_trace "$clock_pattern" health-retry-clock
fi
if [[ $provider_mode_requested == --through-provider-directories ]]; then
    directory_mode=exact
    if [[ $provider_tasks == true ]]; then
        directory_mode=prefix
        if [[ $provider_i2c == true ]]; then
            compare_trace '^(EEPROM_CALL|EEPROM_COPY|LINE_BRANCH|LINE_DELAY|TICK_ARM|TICK_WAIT) ' health-provider-i2c
        fi
        compare_trace '^(ISOLATED_MONITOR|PROVIDER_LIFECYCLE|PROVIDER_ACTIVATE|PROVIDER_OBJECT|TASK_LINK|I2C_LAYOUT|I2C_STORE|I2C_DATA_READ|PJFS_WORKER_COPY|OUTSTANDING) ' health-provider-tasks
    fi
    compare_trace '^(ISOLATED_POLL_LIMIT|LOOKUP_SPLIT|REPORT_RESUMED|VFS_BUDGET|VFS_RETURN|VFS_CALL|PROVIDER_NEXT_PATH|DIRECTORY_HANDOFF|PEER_TRANSFER|THIRD_PATH) ' health-provider-directories "$directory_mode"
fi
if [[ $provider_receive == true ]]; then
    compare_trace '^(BLACKBOX_SLICE|BLACKBOX_END|PROVIDER_WAIT|PROVIDER_RX) ' health-provider-receive "$receive_mode"
fi
if [[ $provider_clients == true ]]; then
    earlier=$(grep -c '^PROVIDER_RX ' evidence/lifecycle/health-provider-receive.log)
    awk -v earlier="$earlier" '
        /^PROVIDER_RX / {if (++seen > earlier) print}
        /^SAME_TASK_RESTART 43 91 |^BLACKBOX_SEND_WAIT 0x25d80000 |^BUSY_BOARD_RESULT .*resumed client BLACKBOX delivery$/ {print}
    ' "$log" > "$scratch/clients"
    if [[ $provider_queue == true ]]; then
        count=$(wc -l < evidence/lifecycle/health-provider-clients.log)
        head -n "$count" "$scratch/clients" > "$scratch/clients-prefix"
        diff -u evidence/lifecycle/health-provider-clients.log "$scratch/clients-prefix"
        prior=$(grep -c '^PROVIDER_RX ' evidence/lifecycle/health-provider-clients.log)
        awk -v skip="$((earlier + prior))" '
            /^PROVIDER_RX / {if (++seen > skip) print}
            /^BLACKBOX_RECORDED_COUNT 0x25cd8300 |^PJFS_PAIRED 13 |^PJFS_REPOST FSS / {print}
        ' "$log" > "$scratch/queue"
        diff -u evidence/lifecycle/health-provider-queue.log "$scratch/queue"
    else
        diff -u evidence/lifecycle/health-provider-clients.log "$scratch/clients"
    fi
fi
log=$full_log
# Check the kernel event stream separately from the diagnostic lines above.
"${REPLAY_PYTHON:-python3}" -B - "$log" "${2:-}" <<'PY'
import json
import sys

with open(sys.argv[1]) as trace:
    rows = [json.loads(line) for line in trace if line.startswith('{"event":')]
extended = bool(sys.argv[2])
rtc_run = sys.argv[2] == "--through-provider-rtc"
usb_run = rtc_run or sys.argv[2] == "--through-provider-usb"
syslog_run = usb_run or sys.argv[2] == "--through-provider-syslog"
queue_run = syslog_run or sys.argv[2] == "--through-provider-queue"
clients_run = queue_run or sys.argv[2] == "--through-provider-clients"
receive_run = clients_run or sys.argv[2] == "--through-provider-receive"
i2c_run = receive_run or sys.argv[2] == "--through-provider-i2c"
task_run = i2c_run or sys.argv[2] == "--through-provider-tasks"
directories = task_run or sys.argv[2] == "--through-provider-directories"
third = directories or sys.argv[2].startswith("--through-third-directory")
if directories:
    from offline.provider_progress import CHECKPOINT, HANDOFF, check_provider
    if task_run:
        from offline.provider_tasks import check_lifecycle

        import gzip
        import hashlib
        from itertools import islice

        end, = [i for i, row in enumerate(rows) if row["event"] == HANDOFF]
        assert end + 1 == 160718
        digest = hashlib.sha256()
        with open(sys.argv[1], "rb") as source:
            lines = (line for line in source if line.startswith(b'{"event":'))
            for line in islice(lines, end + 1):
                digest.update(line)
        assert digest.hexdigest() == "fa322c66d8effb09d91f86a2f767b11b93b80ee554c1566b3434aa833541ee54"
        if i2c_run:
            from offline.check_provider_i2c_lifecycle import check_continuation, check_event_history

            if rtc_run:
                import os
                from offline.check_health_route_trace import check_route
                from offline.check_provider_rtc_trace import check_continuation as check_rtc, read_trace

                bit = int(os.environ["REPLAY_RTC_BIT24"])
                start = 174900
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "c13b56b584b9fa0a15f27b79ce41bb5a258f87e6ae5fb15220e674af2d7b45d8"
                with open(sys.argv[1]) as source:
                    owner, attempts = check_route(line for line in source if line.startswith((
                        "HEALTH_ROUTE ", "HEALTH_SERVICE_ARGUMENTS ", "HEALTH_LOOKUP_FRAMES ")))
                lookups = [r for r in rows if r["event"] == "runtime resource lookup reply"
                           and r.get("partition") == 8 and r["name"] == "iLOService"]
                assert len(lookups) == attempts == 200
                assert all(r["task"] == owner and r["response_word"] == 138 for r in lookups)
                assert rows[start:] == read_trace(f"rtc-{bit}")
                check_rtc(rows[171279:start], rows[start:], bit)
                rows = rows[:start]
            if usb_run:
                from offline.check_provider_usb_trace import check_usb_continuation

                start = 171279
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "106545b20d04a13649d96e9bbf851ec869e876da4c2dbe57dcdcfa3469de6200"
                check_usb_continuation(rows[170334:start], rows[start:])
                with gzip.open("evidence/lifecycle/health-provider-usb.ndjson.gz", "rt") as expected:
                    assert rows[start:] == [json.loads(line) for line in expected]
                rows = rows[:start]
            if syslog_run:
                from offline.check_provider_syslog_trace import check_syslog

                start = 170334
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "f1639072c2cf37b9d093fbc134887641aaa62fda79c97f8cdcb680721aaf983f"
                check_syslog(rows[168912:start], rows[start:])
                with gzip.open("evidence/lifecycle/health-provider-syslog.ndjson.gz", "rt") as expected:
                    assert rows[start:] == [json.loads(line) for line in expected]
                rows = rows[:start]
            if queue_run:
                from offline.check_provider_queue_trace import check_queue

                start = 168912
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "dd93b93799b7dccadcbe37272f3ccde3ce61f3746281b6c6792771882b68f3c0"
                check_queue(rows[168585:start], rows[start:])
                with gzip.open("evidence/lifecycle/health-provider-queue.ndjson.gz", "rt") as expected:
                    assert rows[start:] == [json.loads(line) for line in expected]
                rows = rows[:start]
            if clients_run:
                from offline.check_provider_clients_trace import check_clients

                start = 168585
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "ee5af9213b7c9b821e9ec7d8c54d5bf9d9f064a2938350b79575b382843a2a74"
                check_clients(rows[161974:start], rows[start:])
                with gzip.open("evidence/lifecycle/health-provider-clients.ndjson.gz", "rt") as expected:
                    assert rows[start:] == [json.loads(line) for line in expected]
                print("Verified 19 queued event clients, four replies and the resumed client's BLACKBOX delivery.")
                rows = rows[:start]
            if receive_run:
                from offline.check_provider_receive_trace import check_receives

                start = 161974
                with open(sys.argv[1], "rb") as source:
                    events = (line for line in source if line.startswith(b'{"event":'))
                    prefix = hashlib.sha256()
                    for line in islice(events, start):
                        prefix.update(line)
                assert prefix.hexdigest() == "353ddb44db420cb02de3d0085c660b797ca29ee039d2dff369b820d5ec922c55"
                check_receives(rows[end:start], rows[start:])
                with gzip.open("evidence/lifecycle/health-provider-receive.ndjson.gz", "rt") as expected:
                    assert rows[start:] == [json.loads(line) for line in expected]
                rows = rows[:start]
            last, = [i for i, row in enumerate(rows) if row["event"] == "I2C request at provider tick wait"]
            check_event_history(rows[end:])
            check_continuation(rows[last:])
            with gzip.open("evidence/lifecycle/health-provider-i2c.ndjson.gz", "rt") as expected:
                assert rows[last:] == [json.loads(line) for line in expected]
            print("Verified the EEPROM cache request, two pending clocks, nested iLOEvents reply and original sender resumption.")
            rows = rows[:last+1]
        check_lifecycle(rows[end:])
        with gzip.open("evidence/lifecycle/health-provider-tasks.ndjson.gz", "rt") as expected:
            assert rows[end:] == [json.loads(line) for line in expected]
        rows = rows[:end+1]

    boundary, = [i for i, row in enumerate(rows) if row["event"] == CHECKPOINT]
    provider_id = rows[boundary]["task"]
    first_entry = next(i for i, row in enumerate(rows) if row["event"] == "provider directory entry")
    progress = check_provider(rows[first_entry:], provider_id)
    assert progress.finished == 6 and progress.attempts == 198
    reporter, = [row for row in rows if row["event"] == "PJFS child activated" and row["name"] == "report_diags"]
    followup = rows[boundary+1:]
    rows = rows[:boundary]
idle_clock = third or sys.argv[2] == "--through-idle-clock"
if third:
    service_index, = [i for i, r in enumerate(rows) if r["event"] == "native single-page service copy" and r["length"] == 276]
    split = next(i for i in range(service_index + 1, len(rows))
                 if rows[i]["event"] == "partition resumed with verified initial mapping" and rows[i]["partition"] == 6)
    assert rows[split-1].get("name") == "BLACKBOX" and rows[split]["task"] == rows[service_index]["worker"]
    extra, rows = rows[split:], rows[:split]
deferred = idle_clock or sys.argv[2] == "--through-deferred-log"
follow_provider = deferred or sys.argv[2] == "--through-provider-vfs"
if deferred:
    complete = rows
    second = [i for i, r in enumerate(rows) if r["event"] == "svcsILO VFS timer budget"][1]
    provider_task = rows[second]["task"]
    boundary = next(i for i, r in enumerate(rows) if i > second and r["event"] == "native peer timer wait"
                    and r["task"] == provider_task and r["handle"] == 49)
    rows = rows[:boundary + 1]
    continuation = complete[boundary + 1:]
    if idle_clock:
        end = next(i for i, r in enumerate(continuation) if r["event"] == "deferred BLACKBOX reply") + 1
        peers = continuation[end:]
        continuation = continuation[:end]
if follow_provider:
    full = rows
    first_split = next(i for i, r in enumerate(full) if r["event"] == "STACKVAS command 4 delivered")
    rows = full[:first_split + 1]
lookups = [r for r in rows if r["event"] == "runtime resource lookup reply"]
health = [r for r in lookups if r["partition"] == 8 and r["name"] == "iLOService"]
provider = [r for r in lookups if r["partition"] == 25 and r["name"] == "__ghs_VFSClientConnection"]
assert (len(health), len(provider)) == ((10, 11) if extended else (7, 8))
for group in (health, provider):
    assert all(row["response_word"] == 138 for row in group)
    assert len({(row["task"], row["descriptor"]) for row in group}) == 1
task = health[0]["task"]
waits = [row for row in rows[rows.index(health[0]):]
         if row["event"] == "native peer timer wait" and row["task"] == task]
assert len(waits) == len(health)
assert all(row["handle"] == 66 and row["remaining_q32"] == 1 << 29 for row in waits)
if extended:
    first = next(i for i, row in enumerate(rows) if row["event"] == "native task switch"
                 and row["partition"] == 12 and (row["handle"], row["operation"]) == (78, 88))
    suffix = rows[first:]
    worker, client = suffix[0]["task"], suffix[0]["next_task"]
    sends = [r for r in suffix if r["event"] == "stackvas filesystem request"]
    assert all(r["task"] == client for r in sends)
    assert [r["command"] for r in sends] == [18, 8, 18, 8, 13, 13, 13, 13, 4]
    assert [r["path"] for r in sends] == ["i:/vol0/cfg", "i:/vol0/cfg/ipv6_et0.bin"] * 2 + [""] * 5
    prepared = [r for r in suffix if r["event"] == "stackvas filesystem reply prepared"]
    assert [r["command"] for r in prepared] == [r["command"] for r in sends[:-1]]
    assert [r["first"] for r in prepared] == [0, 0xffffffff, 0, 0, 16, 4, 4, 379]
    assert [r["third"] for r in prepared] == [0, 2, 0, 0, 0, 0, 0, 0]
    replies = [r for r in suffix if r["event"] == "PJFS client reply completed" and r["task"] == client]
    assert all(r["worker"] == worker and r["status"] == 0 and r["first_bytes"] == 16 for r in replies)
    assert [r["second_bytes"] for r in replies] == [28, 0, 28, 0, 0, 0, 0, 0]
    assert any(r["event"] == "STACKVAS command 4 delivered" and r["task"] == client
               and r["worker"] == worker for r in suffix)
    print("Matched eight PJFS replies and delivery of the split STACKVAS command 4 header.")
else:
    last = rows[-1]
    assert last["event"] == "native task switch" and last["partition"] == 12
    assert (last["handle"], last["operation"], last["state"]) == (78, 88, 0)
if follow_provider:
    def select(name, task=None):
        return [r for r in full if r["event"] == name and (task is None or r["task"] == task)]

    def requests(owner, name):
        return [r for r in select("runtime resource lookup reply", owner) if r["name"] == name]

    health = requests(task, "iLOService")
    owner = provider[0]["task"]
    provider = requests(owner, "__ghs_VFSClientConnection")
    assert (len(health), len(provider)) == (33, 34)
    assert all(r["response_word"] == 138 for r in health + provider)
    assert len({r["descriptor"] for r in health}) == 1
    waits = [r for r in full[full.index(health[0]):] if r["event"] == "native peer timer wait" and r["task"] == task]
    assert len(waits) == len(health)
    assert all((r["handle"], r["remaining_q32"]) == (66, 1 << 29) for r in waits)
    budget = select("svcsILO VFS timer budget", owner)
    assert [(r["seconds"], r["intervals"]) for r in budget] == [(4, 32)] * 2
    assert [r["callers"].split()[7] for r in budget] == ["0x100e4", "0x100ec"]
    assert [r["remaining"] for r in select("svcsILO VFS call", owner)] == list(range(32, -1, -1)) + [32]
    assert [r["remaining"] for r in select("svcsILO VFS sleep", owner)] == list(range(32, 0, -1)) + [32]
    assert [r["result"] for r in select("svcsILO VFS exhausted", owner)] == [138]
    assert [r["status"] for r in select("svcsILO VFS helper return", owner)] == [209]
    start = full.index(budget[0])
    end = full.index(budget[1])
    timers = [r for r in full[start:end] if r["event"] == "runtime lookup timer armed" and r["task"] == owner]
    assert len(timers) == 32
    assert all((r["handle"], r["remaining_q32"]) == (49, 1 << 29) for r in timers)
    assert [r["board_counter"] for r in timers] == list(range(8352042, 12352042, 125000))
    attempts = [r["event"] for r in full[start:end] if r.get("task") == owner and r["event"] in (
        "svcsILO VFS call", "runtime resource lookup reply", "svcsILO VFS sleep",
        "svcsILO VFS exhausted", "svcsILO VFS helper return", "runtime lookup timer armed")]
    lookup = ["svcsILO VFS call", "runtime resource lookup reply"]
    assert attempts == (lookup + ["svcsILO VFS sleep", "runtime lookup timer armed"]) * 32 + lookup + [
        "svcsILO VFS exhausted", "svcsILO VFS helper return"]
    after_timeout = full[full.index(select("svcsILO VFS helper return", owner)[0]):end]
    sent = [r for r in after_timeout if r["event"] == "svcsILO filesystem request" and r["task"] == owner]
    assert [(r["command"], r["path"]) for r in sent] == [(6, "i:/vol0/certs"), (4, "")]
    received = [r for r in after_timeout if r["event"] == "PJFS client reply completed" and r["task"] == owner]
    assert len(received) == 2
    assert all((r["worker"], r["status"], r["first_bytes"], r["second_bytes"]) == (worker, 0, 16, 0) for r in received)
    assert full[-1]["event"] == "native peer timer wait" and full[-1]["task"] == owner and full[-1]["handle"] == 49
    arm, = select("preempted timer arm", owner)
    assert arm["duration"] == 1 << 29 and 0 < full[-1]["remaining_q32"] < arm["duration"]
    assert len(select("supervisor restart")) == 20
    assert len(select("semaphore ownership before dispatch")) == 1
    print("Observed 32 native VFS waits, status 209, two PJFS replies and a second lookup cycle.")
print(f"Reproduced {len(health) - 1} HEALTH retries, {len(provider)} svcsILO filesystem lookups and PJFS preemption.")
if deferred:
    def later(name):
        return [r for r in continuation if r["event"] == name]

    sleep, = later("provider still asleep at HEALTH deadline")
    assert sleep["task"] == provider_task and sleep["timer"] == arm["record"]
    assert sleep["request"] == sleep["head"] and sleep["link"] & ~3 == sleep["timer"] + 12
    assert sleep["deadline"] == arm["deadline"] and sleep["remaining_q32"] == 53687092
    missed = [r for r in later("runtime resource lookup reply") if r["task"] in (task, owner)]
    assert [(r["task"], r["name"], r["response_word"]) for r in missed] == [
        (task, "iLOService", 138), (owner, "__ghs_VFSClientConnection", 138)]
    assert continuation.index(sleep) < continuation.index(missed[0]) < continuation.index(missed[1])
    assert [r["remaining"] for r in later("svcsILO VFS call")] == [31]
    pair, = later("deferred BLACKBOX pair")
    delivery, = later("deferred BLACKBOX delivery")
    reply, = later("deferred BLACKBOX reply")
    assert continuation.index(pair) < continuation.index(delivery) < continuation.index(reply)
    for field in ("task", "worker", "request", "peer"):
        assert pair[field] == delivery[field] == reply[field]
    assert delivery["cursor"] == pair["local"] + 32 and pair["size"] == delivery["received"] == 4164
    assert pair["sha256"] == delivery["sha256"] and reply["count"] == 4 and delivery["pages"] == 5
    assert reply["selected"] == pair["task"] and continuation[-1] == reply
    switches = later("native task switch")[-3:]
    assert [(r["partition"], r["task"], r["next_task"]) for r in switches] == [
        (5, pair["task"], pair["selected"]), (22, pair["selected"], pair["worker"]),
        (34, pair["worker"], reply["selected"])]
    assert (switches[0]["handle"], switches[0]["operation"], switches[0]["state"]) == (133, 152, 0)
    assert (switches[1]["handle"], switches[1]["operation"], switches[1]["state"]) == (78, 153, 21)
    assert (switches[2]["handle"], switches[2]["operation"], switches[2]["state"]) == (1, 56, 21)
    print("Verified the offset timer deadlines, deferred 4164-byte delivery and four-byte reply.")
if idle_clock:
    def peer_events(name, actor=None):
        return [r for r in peers if r["event"] == name and (actor is None or r.get("task") == actor)]

    health_more = peer_events("runtime resource lookup reply", task)
    vfs_more = peer_events("runtime resource lookup reply", owner)
    assert len(health_more) == len(vfs_more) == 29
    assert all(r["name"] == "iLOService" and r["descriptor"] == health[0]["descriptor"] for r in health_more)
    assert all(r["name"] == "__ghs_VFSClientConnection" for r in vfs_more)
    assert all(r["response_word"] == 138 for r in health_more + vfs_more)
    assert sum(r.get("synchronous", 0) for r in vfs_more) == 16
    calls = ("svcsILO VFS call", "runtime resource lookup reply", "svcsILO VFS sleep")
    assert [r["event"] for r in peers if r.get("task") == owner and r["event"] in calls] == list(calls) * 29
    assert [r["remaining"] for r in peer_events("svcsILO VFS call")] == list(range(30, 1, -1))
    assert not peer_events("svcsILO VFS helper return")
    waits = peer_events("native peer timer wait", task) + peer_events("timer blocked into idle", task)
    assert len(waits) == 29 and all(r["handle"] == 66 and r["remaining_q32"] == 1 << 29 for r in waits)
    idle_wait, = peer_events("timer blocked into idle", task)
    clocks = peer_events("idle clock delivery")
    assert len(clocks) == 238 and all(r["deadline"] <= r["now"] for r in clocks)
    assert all(a["counter"] < b["counter"] and a["now"] < b["now"] for a, b in zip(clocks, clocks[1:]))
    expires, = [r for r in clocks if r["deadline"] == idle_wait["deadline"]]
    assert expires["counter"] == 14852042 and peers.index(idle_wait) < peers.index(expires)
    after = next(i for i, r in enumerate(peers) if i > peers.index(idle_wait) and r.get("task") == task
                 and r["event"] == "runtime resource lookup reply")
    assert peers.index(expires) < after
    deferred_rows = [r for r in peers if r["event"].startswith("deferred BLACKBOX ")]
    assert len(deferred_rows) == 27
    for i in range(0, len(deferred_rows), 3):
        start, finish, result = deferred_rows[i:i+3]
        assert [r["event"] for r in (start, finish, result)] == [
            "deferred BLACKBOX pair", "deferred BLACKBOX delivery", "deferred BLACKBOX reply"]
        for key in ("request", "peer", "worker", "task"):
            assert start[key] == finish[key] == result[key]
        assert start["sha256"] == finish["sha256"] and start["size"] == finish["received"] == 4164
        assert finish["cursor"] == start["local"] + 32 and result["count"] == 4
    delayed, = [r for r in deferred_rows[2::3] if r["selected"] != r["task"]]
    frames = [r for r in peers[peers.index(delayed)+1:] if r["event"] == "partition resumed with verified initial mapping"]
    assert frames[0]["task"] == delayed["selected"] and frames[0]["partition"] == 29
    assert next(r for r in frames if r["task"] == delayed["task"])["entry"] == 0x1780a28
    gpio, rom, queued, returned, service = peer_events("native single-page service copy")
    assert [(r["length"], r["advance"], r["reply"]) for r in (gpio, rom, queued, returned, service)] == [
        (12, 32, 0), (280, 16, 1), (20, 32, 0), (280, 16, 1), (276, 32, 0)]
    assert rom["tx"] == queued["rx"] == returned["tx"] and queued["tx"] == returned["rx"] == service["tx"]
    assert queued["worker"] == rom["task"] == returned["task"]
    assert queued["task"] == returned["worker"] == service["task"]
    for transfer, name, handle in ((gpio, "GpioService", 135), (service, "SpiService", 102)):
        lookup, = [r for r in peer_events("runtime resource lookup reply", transfer["task"]) if r["name"] == name]
        assert lookup["response_word"] == 0 and lookup["handle"] == handle and lookup["target"]
        assert peers.index(lookup) < peers.index(transfer)
    polls = peer_events("modeled GPIO indexed read", gpio["worker"])
    assert [r["pc"] for r in polls] == [0x10a68] + [0x10a9c] * 46
    assert all((r["writes"], r["reads"], r["value"], r["requested"]) == (1, 2, 0, 128) for r in polls)
    repost, = peer_events("ROM service repost paired before copying")
    assert repost["receive"] == rom["tx"] and peer_events("native task switch")[-1]["next_task"] == service["worker"]
    print("Verified 62 HEALTH retries, 64 VFS attempts, 238 idle clock deliveries and five peer transfers.")
if third:
    def observed(name, actor=None):
        return [r for r in extra if r["event"] == name and (actor is None or r.get("task") == actor)]

    grid = 500 if sys.argv[2].endswith("-500us") else 1000
    count, samples = (799, 721) if grid == 500 else (439, 361)
    device = service["worker"]
    assert len(observed("native task switch")) == 224
    assert all(r["next_task"] != r["task"] for r in observed("native task switch"))
    assert [r["pc"] for r in extra if r["event"] in ("discarded peripheral write", "modeled peripheral setup read")] == [
        0x10664, 0x10894, 0x108a4, 0x10674, 0x10094, 0x10838, 0x10848, 0x10694, 0x106a8]
    assert [r["index"] for r in observed("modeled peripheral busy", device)] == list(range(count))
    wait_types = ("native peer timer wait", "timer blocked into idle")
    device_calls = [r for r in extra if r.get("task") == device and r["event"] in (*wait_types, "modeled peripheral busy")]
    assert len(device_calls) == count * 2
    for sample, wait in zip(device_calls[::2], device_calls[1::2]):
        assert sample["event"] == "modeled peripheral busy" and wait["event"] in wait_types
        assert wait["handle"] == 55 and wait["remaining_q32"] == 4294
    clocks = observed("idle clock delivery")
    assert all(r["deadline"] <= r["now"] for r in clocks)
    assert all(a["counter"] < b["counter"] and a["now"] < b["now"] for a, b in zip(clocks, clocks[1:]))
    sampled = observed("modeled idle sample")
    assert len(sampled) == samples and sampled[0]["base"] == 16324593
    last_poll = None
    for i, row in enumerate(extra):
        if row["event"] == "modeled peripheral busy":
            last_poll = row["index"]
        if row["event"] == "modeled idle sample":
            assert last_poll >= 51 and row["task"] == device and extra[i-1]["event"] == "timer blocked into idle"
            assert 0 < row["counter"] - row["base"] == row["delay"] <= grid
            irq = extra[i+1]
            assert irq["event"] == "idle clock delivery" and irq["counter"] == row["counter"] and irq["task"] == device
            assert irq["now"] - row["health_deadline"] <= 4295
    tx, rx = observed("native single-page service copy")
    repost, = observed("ROM service repost with pending receive")
    assert (tx["task"], tx["worker"], tx["rx"], tx["tx"]) == (rx["worker"], rx["task"], rx["tx"], rx["rx"])
    assert tx["worker"] == repost["task"] == rom["task"] and tx["rx"] == repost["renewed"] != repost["pending"]
    assert [(r["reply"], r["length"], r["declared"]) for r in (tx, rx)] == [(0, 20, 20), (1, 280, 276)]

    health_tail = observed("runtime resource lookup reply", task)
    assert len(health_tail) == 4 and all(r["name"] == "iLOService" and r["response_word"] == 138
                                         and r["descriptor"] == health[0]["descriptor"] for r in health_tail)
    waits = observed("native peer timer wait", task)
    assert len(waits) == 4 and all(r["handle"] == 66 and r["remaining_q32"] == 1 << 29 for r in waits)
    vfs_tail = observed("runtime resource lookup reply", owner)
    assert len(vfs_tail) == 4 and all(r["name"] == "__ghs_VFSClientConnection" and r["response_word"] == 138 for r in vfs_tail)
    assert [r["remaining"] for r in observed("svcsILO VFS call", owner)] == [1, 0, 32, 31]
    assert [r["remaining"] for r in observed("svcsILO VFS sleep", owner)] == [1, 32, 31]
    assert [r["result"] for r in observed("svcsILO VFS exhausted", owner)] == [138]
    returned, = observed("svcsILO VFS helper return", owner)
    budget, = observed("svcsILO VFS timer budget", owner)
    assert returned["status"] == 209 and (budget["seconds"], budget["intervals"]) == (4, 32)
    assert "0x100f4" in budget["callers"].split()
    requests = observed("svcsILO filesystem request", owner)
    assert [(r["command"], r["path"]) for r in requests] == [(6, "i:/vol0/kerberos"), (4, "")]
    headers = observed("svcsILO filesystem header and path delivered")
    replies = observed("PJFS client reply completed", owner)
    assert [h["path_bytes"] for h in headers] == [17, 0] and len(replies) == 2
    order = [returned]
    for request, header, reply in zip(requests, headers, replies):
        assert header["descriptor"] == request["descriptor"] and header["client"] == owner
        assert header["worker"] == reply["worker"] and (reply["status"], reply["first_bytes"]) == (0, 16)
        order.extend((request, header, reply))
    order.append(budget)
    assert [row for row in extra if row["event"] in {item["event"] for item in order}] == order
    restarts = observed("supervisor restart")
    assert len(restarts) == 11 and len(observed("native same-task restart")) == 6
    assert all(r["operation"] == 185 and r["task"] == headers[1]["worker"] and r["next_r3"] == r["prior_r3"] + 128
               for r in restarts)
    assert all(a["next_r3"] == b["prior_r3"] for a, b in zip(restarts, restarts[1:]))
    for i, row in enumerate(extra):
        if row["event"] == "native same-task restart":
            assert extra[i-1]["event"] == "supervisor restart" and row["task"] == row["next_task"] == extra[i-1]["task"]
            assert row["state"] == 0 and row["pc"] == row["resume"] == 0x1780a6c
            assert extra[i+1]["task"] == row["task"] and extra[i+1]["entry"] == row["pc"]
    assert extra[-2]["event"] == "timer blocked into idle" and extra[-2]["task"] == owner
    assert extra[-2]["remaining_q32"] == 1 << 29 and extra[-2]["handle"] == 49
    assert extra[-1]["event"] == "idle clock delivery" and extra[-1]["now"] < extra[-2]["deadline"]
    print(f"Verified replay at {grid} us with {count} modeled busy samples, 66 HEALTH retries and the third VFS cycle.")
if directories:
    assert (reporter["handle"], reporter["priority"]) == (87, 120)
    assert len({task, reporter["child"], provider_id}) == 3
    for actor, timer, repeats in ((task, 66, 130), (reporter["child"], 91, 38)):
        replies = 0
        waiting = False
        for row in followup:
            if row.get("task") != actor:
                continue
            if row["event"] == "runtime resource lookup reply":
                assert not waiting and (row["name"], row["response_word"]) == ("iLOService", 138)
                waiting = True
                replies += 1
            if row["event"] in wait_types:
                assert waiting and (row["handle"], row["remaining_q32"]) == (timer, 1 << 29)
                waiting = False
        assert not waiting and replies == repeats
    resumed = [r for r in followup if r["event"] == "scheduled PJFS reporter after timer wait"]
    assert len(resumed) == 38 and all((r["task"], r["priority"], r["handle"]) ==
                                     (reporter["child"], reporter["priority"], reporter["handle"]) for r in resumed)
    split = [r for r in followup if r["event"] == "runtime resource lookup reply" and "first_page" in r]
    assert [(r["partition"], r["descriptor"] % 4096) for r in split] == [(45, 0xfe8), (11, 0xfbc), (48, 0xfe0)]
    assert all(r["name"] == "MRFYIRAM" and r["response_word"] == 0 and r["first_page"] != r["second_page"]
               and r["cursor"] == r["descriptor"] + 264 for r in split)
    switches = [r for r in followup if r["event"] == "native task switch"]
    assert len(switches) == 5052 and all(r["task"] != r["next_task"] for r in switches)
    # Reuse the device's task identity from before the third checkpoint. Every
    # poll requests a native delay. Only direct blocks into Idle get a grid sample.
    stream = iter(r for r in followup if r.get("task") == device and r["event"] in
                  (*wait_types, "modeled peripheral busy", "modeled idle sample", "idle clock delivery"))
    delivered = 0
    for index in range(count, 17171):
        poll, wait = next(stream), next(stream)
        assert poll["event"] == "modeled peripheral busy" and poll["index"] == index
        assert wait["event"] in wait_types and (wait["handle"], wait["remaining_q32"]) == (55, 4294)
        if wait["event"] == "timer blocked into idle":
            sample, irq = next(stream), next(stream)
            assert sample["event"] == "modeled idle sample" and irq["event"] == "idle clock delivery"
            assert 0 < sample["delay"] == sample["counter"] - sample["base"] <= grid
            assert irq["counter"] == sample["counter"] and irq["now"] - sample["health_deadline"] <= 4295
            delivered += 1
    assert next(stream, None) is None and delivered == 15877
    previous = clocks[-1]
    for row in followup:
        if row["event"] == "idle clock delivery":
            assert row["now"] >= row["deadline"] and row["counter"] > previous["counter"]
            assert row["now"] > previous["now"]
            previous = row
    transfers = [r for r in followup if r["event"] == "native single-page service copy"]
    assert [(r["reply"], r["length"], r["declared"]) for r in transfers] == [(0, 20, 20), (1, 280, 276)] * 3
    print("Verified 196 HEALTH retries, 38 separate reporter retries, 198 VFS attempts and entry to 0x1f10c.")
PY
