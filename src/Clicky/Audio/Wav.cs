using System.IO;
using System.Text;

namespace Clicky.Audio;

/// <summary>Wraps raw PCM16 bytes in a minimal WAV container.</summary>
public static class Wav
{
    public static byte[] FromPcm16(byte[] pcm, int sampleRate = AudioCapture.SampleRate, int channels = AudioCapture.Channels)
    {
        using var ms = new MemoryStream();
        using var w = new BinaryWriter(ms, Encoding.ASCII, leaveOpen: true);

        int byteRate = sampleRate * channels * 2;
        short blockAlign = (short)(channels * 2);

        w.Write(Encoding.ASCII.GetBytes("RIFF"));
        w.Write(36 + pcm.Length);
        w.Write(Encoding.ASCII.GetBytes("WAVE"));

        w.Write(Encoding.ASCII.GetBytes("fmt "));
        w.Write(16);                 // PCM fmt chunk size
        w.Write((short)1);           // PCM
        w.Write((short)channels);
        w.Write(sampleRate);
        w.Write(byteRate);
        w.Write(blockAlign);
        w.Write((short)16);          // bits per sample

        w.Write(Encoding.ASCII.GetBytes("data"));
        w.Write(pcm.Length);
        w.Write(pcm);

        w.Flush();
        return ms.ToArray();
    }
}
