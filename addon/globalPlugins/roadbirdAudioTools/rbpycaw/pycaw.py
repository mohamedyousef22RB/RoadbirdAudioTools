"""
Python wrapper around the Core Audio Windows API.
"""

# import here all newly split up modules,
# to keep backwards compatibility

# flake8: noqa
# yes, the imports are unused

from rbpycaw.api.audioclient import IAudioClient, ISimpleAudioVolume
from rbpycaw.api.audioclient.depend import WAVEFORMATEX
from rbpycaw.api.audiopolicy import (
    IAudioSessionControl,
    IAudioSessionControl2,
    IAudioSessionEnumerator,
    IAudioSessionEvents,
    IAudioSessionManager,
    IAudioSessionManager2,
    IAudioSessionNotification,
    IAudioVolumeDuckNotification,
)
from rbpycaw.api.endpointvolume import (
    IAudioEndpointVolume,
    IAudioEndpointVolumeCallback,
    IAudioMeterInformation,
)
from rbpycaw.api.endpointvolume.depend import (
    AUDIO_VOLUME_NOTIFICATION_DATA,
    PAUDIO_VOLUME_NOTIFICATION_DATA,
)
from rbpycaw.api.mmdeviceapi import (
    IMMDevice,
    IMMDeviceCollection,
    IMMDeviceEnumerator,
    IMMEndpoint,
    IMMNotificationClient,
)
from rbpycaw.api.mmdeviceapi.depend import IPropertyStore
from rbpycaw.api.mmdeviceapi.depend.structures import (
    PROPERTYKEY,
    PROPVARIANT,
    PROPVARIANT_UNION,
)
from rbpycaw.constants import (
    AUDCLNT_SHAREMODE,
    DEVICE_STATE,
    STGM,
    AudioDeviceState,
    EDataFlow,
    ERole,
)
from rbpycaw.utils import AudioDevice, AudioSession, AudioUtilities
