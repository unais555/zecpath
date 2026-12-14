
import io
import wave


class AudioProcessor:

    @staticmethod
    def pcm_to_wav(
        audio_bytes,
        sample_rate=16000,
        channels=1,
        sample_width=2,
    ):
        """
        Convert raw PCM audio bytes into WAV format.

        Defaults:
        16 kHz, mono, 16-bit PCM.
        """

        wav_buffer = io.BytesIO()

        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(sample_width)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(audio_bytes)

        wav_buffer.seek(0)

        return wav_buffer
