// pf-voix : les voix de Windows (OneCore : Hortense, Julie, Paul... celles du Narrateur) pour le pont
// compagnon, a la place de « say » sur Mac. Le Pi les demande par la liaison (« dire ») et joue le son.
//
//   pf-voix liste                          une voix par ligne : <nom>\t<langue> (ex. « Julie\tfr-FR »)
//   pf-voix dire <nom> <vitesse> <wav>     dit l'entree standard (UTF-8) dans <wav> ; vitesse 0,5 a 6 (1 = normale)
//
// Le WAV est celui de Windows (16 bits, mono, en general 16 ou 24 kHz) : le pont le remet au format du
// Pi (PCM 16 bits mono 22 050 Hz). Compile par construire.ps1, sans rien telecharger.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using Windows.Foundation;
using Windows.Media.SpeechSynthesis;
using Windows.Storage.Streams;

static class PfVoix
{
    const int MAX_TEXTE = 20000;

    static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            if (args.Length >= 1 && args[0] == "liste")
            {
                foreach (var v in SpeechSynthesizer.AllVoices)
                    Console.Out.Write(Nom(v) + "\t" + v.Language + "\n");
                return 0;
            }
            if (args.Length == 4 && args[0] == "dire")
                return Dire(args[1], args[2], args[3]);
            Console.Error.WriteLine("usage : pf-voix liste | dire <nom> <vitesse> <wav>");
            return 64;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(e.GetType().Name + " : " + e.Message.Trim());
            return 2;
        }
    }

    // « Microsoft Julie » -> « Julie » (le nom que le Pi annonce et redonne)
    static string Nom(VoiceInformation v)
    {
        string n = v.DisplayName;
        return n.StartsWith("Microsoft ") ? n.Substring("Microsoft ".Length) : n;
    }

    static int Dire(string nom, string vitesse, string sortie)
    {
        VoiceInformation voix = SpeechSynthesizer.AllVoices.FirstOrDefault(v => Nom(v) == nom);
        if (voix == null) { Console.Error.WriteLine("voix inconnue : " + nom); return 2; }
        double debit;
        if (!double.TryParse(vitesse, System.Globalization.NumberStyles.Float,
                             System.Globalization.CultureInfo.InvariantCulture, out debit)) debit = 1.0;
        string texte;
        using (var entree = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)))
            texte = entree.ReadToEnd();
        if (texte.Length > MAX_TEXTE) { Console.Error.WriteLine("texte trop long"); return 2; }
        if (texte.Trim().Length == 0) { Console.Error.WriteLine("texte vide"); return 2; }

        using (var synth = new SpeechSynthesizer())
        {
            synth.Voice = voix;
            synth.Options.SpeakingRate = Math.Max(0.5, Math.Min(6.0, debit));
            using (SpeechSynthesisStream flux = Attendre(synth.SynthesizeTextToStreamAsync(texte)))
            using (var lecteur = new DataReader(flux.GetInputStreamAt(0)))
            {
                uint taille = (uint)flux.Size;
                Attendre(lecteur.LoadAsync(taille));
                byte[] octets = new byte[taille];
                lecteur.ReadBytes(octets);
                File.WriteAllBytes(sortie, octets);
            }
        }
        return 0;
    }

    // Attente directe des operations WinRT : sans les extensions .NET (AsTask), qui exigeraient le kit de
    // developpement de Windows pour compiler. Ici, seulement les metadonnees fournies avec le systeme.
    static T Attendre<T>(IAsyncOperation<T> op)
    {
        while (op.Status == AsyncStatus.Started) Thread.Sleep(5);
        if (op.Status != AsyncStatus.Completed)
            throw new InvalidOperationException("synthese interrompue : " + (op.ErrorCode != null ? op.ErrorCode.Message : op.Status.ToString()));
        return op.GetResults();
    }
}
