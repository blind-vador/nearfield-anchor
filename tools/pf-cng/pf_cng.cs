// pf-cng : clé d'identité P-256 gardée par le TPM 2.0 d'un PC Windows (CNG).
//
// Même protocole fermé que pf-enclave (Mac) et pf-tpm (Linux), crate nearfield-pont, module `puce` :
//   pf-cng disponible                      code 0 si le TPM répond (Microsoft Platform Crypto Provider)
//   pf-cng creer <poignee> [--presence]    crée la clé ; affiche la clé publique (base64, SEC1 65 octets)
//   pf-cng publique <poignee>              affiche la clé publique
//   pf-cng signer <poignee> [--raison <t>] signe l'entrée standard (ECDSA P-256/SHA-256, r||s), base64
// Propres à Windows, hors du protocole du crate (gestion de la clé humaine, 2026-12-09) :
//   pf-cng sait                            affiche « geste supprimer » (ce que cette version sait faire)
//   pf-cng supprimer <poignee>             efface la clé dans Windows, puis la poignée
//
// Clé de machine : « Microsoft Platform Crypto Provider », la clé privée ne quitte jamais le TPM,
// utilisable sans interaction. Avec --presence (clé humaine, protocole-v2 §7) : « Microsoft Passport
// Key Storage Provider », soit Windows Hello (PIN, visage ou empreinte) à CHAQUE signature ; la raison
// est affichée par Windows dans la fenêtre de Windows Hello. Le geste à chaque signature n'est exigé
// que si la clé a été créée avec le drapeau « NgcCacheType » ; avant le 2026-12-09, pf-cng ne le
// posait pas, et Windows Hello signait sans rien demander : ces clés anciennes sont à recréer.
//
// La « poignée » est un dossier (chemin absolu) qui contient `cle.txt` : le fournisseur et le nom de
// la clé dans CNG, puis « geste » pour une clé humaine qui l'exige à chaque signature. Elle ne contient
// aucun secret ; la clé n'est utilisable que sur ce PC, par ce compte.
//
// Compilation (sans rien télécharger, compilateur fourni avec Windows) : construire.ps1.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

static class PfCng
{
    const string TPM = "Microsoft Platform Crypto Provider";
    const string HELLO = "Microsoft Passport Key Storage Provider";
    const int MAX_MESSAGE = 1048576;
    // NCRYPT_NGC_CACHE_TYPE_PROPERTY_DEPRECATED : le seul nom que le fournisseur Passport accepte a la creation
    // (essai du 2026-12-09 : « NgcCacheTypeProperty » y est refuse, « operation non prise en charge »).
    const string CACHE_NGC = "NgcCacheType";
    const int GESTE_OBLIGATOIRE = 1;                   // NCRYPT_NGC_CACHE_TYPE_PROPERTY_AUTH_MANDATORY_FLAG

    static int Main(string[] args)
    {
        // Messages en UTF-8 : le crate les relit tels quels (sinon les accents de Windows arrivent abimes).
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            if (args.Length < 1) return Echec(64, "usage : pf-cng disponible|creer|publique|signer ...");
            switch (args[0])
            {
                case "disponible":
                    return TpmPresent() ? 0 : 1;
                case "creer":
                    if (args.Length < 2) return Echec(64, "creer <poignee>");
                    return Creer(args[1], args.Length >= 3 && args[2] == "--presence");
                case "publique":
                    if (args.Length < 2) return Echec(64, "publique <poignee>");
                    using (CngKey cle = Ouvrir(args[1])) { Sortir(Sec1(cle)); }
                    return 0;
                case "signer":
                    if (args.Length < 2) return Echec(64, "signer <poignee>");
                    string raison = (args.Length >= 4 && args[2] == "--raison") ? args[3] : null;
                    return Signer(args[1], raison);
                case "sait":
                    Console.Out.Write("geste supprimer\n");
                    return 0;
                case "supprimer":
                    if (args.Length < 2) return Echec(64, "supprimer <poignee>");
                    return Supprimer(args[1]);
                default:
                    return Echec(64, "commande inconnue");
            }
        }
        catch (ErreurPf e) { return Echec(e.Code, e.Message); }
        catch (CryptographicException e) { return Echec(2, "refuse par Windows : " + e.Message.Trim()); }
        catch (Exception e) { return Echec(2, e.GetType().Name + " : " + e.Message.Trim()); }
    }

    class ErreurPf : Exception
    {
        public readonly int Code;
        public ErreurPf(int code, string message) : base(message) { Code = code; }
    }

    static int Echec(int code, string texte)
    {
        Console.Error.WriteLine(texte);
        return code;
    }

    static void Sortir(byte[] octets)
    {
        Console.Out.Write(Convert.ToBase64String(octets) + "\n");
        Console.Out.Flush();
    }

    static bool TpmPresent()
    {
        try
        {
            // Lève une exception si le fournisseur (donc le TPM) n'est pas utilisable.
            CngKey.Exists("pf-cng-sonde-inexistante", new CngProvider(TPM));
            return true;
        }
        catch (CryptographicException) { return false; }
    }

    static string PoigneeSure(string poignee)
    {
        // Absolu : « X:\... » (pas « \... » ni « X:... », relatifs au lecteur ou au dossier courant).
        bool absolu = poignee.Length >= 3 && char.IsLetter(poignee[0]) && poignee[1] == ':'
                      && (poignee[2] == '\\' || poignee[2] == '/');
        if (!absolu) throw new ErreurPf(2, "poignee : chemin absolu exige");
        if (Directory.Exists(poignee) && (new DirectoryInfo(poignee).Attributes & FileAttributes.ReparsePoint) != 0)
            throw new ErreurPf(2, "poignee : lien refuse");
        return Path.Combine(poignee, "cle.txt");
    }

    static int Creer(string poignee, bool presence)
    {
        string fiche = PoigneeSure(poignee);
        if (File.Exists(poignee) || Directory.Exists(poignee)) throw new ErreurPf(2, "une cle existe deja a cet endroit");
        if (!presence && !TpmPresent()) throw new ErreurPf(1, "aucun TPM 2.0");
        string fournisseur = presence ? HELLO : TPM;
        string nom = presence ? NomHello() : "nearfield-" + Guid.NewGuid().ToString("N");

        var p = new CngKeyCreationParameters();
        p.Provider = new CngProvider(fournisseur);
        // Windows Hello (Passport) refuse qu'on regle l'export ou l'usage (NTE_BAD_FLAGS, « Indicateurs specifies
        // non valides ») : ses cles sont de toute facon non exportables. Reglages reserves a la cle du TPM.
        if (!presence)
        {
            p.ExportPolicy = CngExportPolicies.None;
            p.KeyUsage = CngKeyUsages.Signing;
        }
        p.KeyCreationOptions = CngKeyCreationOptions.None;
        if (presence)
        {
            p.Parameters.Add(new CngProperty("Use Context", Encoding.Unicode.GetBytes("Cle humaine nearfield\0"),
                CngPropertyOptions.None));
            // Sans ce drapeau, Windows Hello garde le geste en cache et signe ensuite SANS rien demander (vu le
            // 2026-12-09 : signature rendue aussitot). NCRYPT_NGC_CACHE_TYPE_PROPERTY_AUTH_MANDATORY_FLAG : le geste
            // (empreinte, visage, PIN) a CHAQUE signature. Ne se pose qu'a la creation.
            p.Parameters.Add(new CngProperty(CACHE_NGC, BitConverter.GetBytes(GESTE_OBLIGATOIRE),
                CngPropertyOptions.None));
            IntPtr devant = GetForegroundWindow();
            if (devant != IntPtr.Zero) p.ParentWindowHandle = devant;
        }
        CngKey cle;
        try { cle = CngKey.Create(CngAlgorithm.ECDsaP256, nom, p); }
        catch (CryptographicException e)
        {
            // La raison de Windows d'abord : « pas configure » n'est qu'une cause possible parmi d'autres.
            if (presence)
                throw new ErreurPf(2, "Windows Hello a refuse de creer la cle humaine : " + e.Message.Trim()
                    + " Si Windows Hello n'est pas encore configure pour ce compte : Parametres, Comptes, "
                    + "Options de connexion, PIN (Windows Hello).");
            throw new ErreurPf(2, "creation refusee : " + e.Message.Trim());
        }
        using (cle)
        {
            Directory.CreateDirectory(poignee);
            File.WriteAllText(fiche, fournisseur + "\n" + nom + "\n" + (presence ? "geste\n" : ""),
                new UTF8Encoding(false));
            Sortir(Sec1(cle));
        }
        return 0;
    }

    // Efface la clé dans Windows (si elle y est encore), puis la poignée : son seul fichier, puis le dossier
    // (jamais un effacement récursif d'un chemin reçu).
    static int Supprimer(string poignee)
    {
        string fiche = PoigneeSure(poignee);
        if (!File.Exists(fiche)) throw new ErreurPf(2, "poignee introuvable");
        try
        {
            using (CngKey cle = Ouvrir(poignee)) { cle.Delete(); }
        }
        catch (ErreurPf) { }   // déjà absente de Windows : seule la poignée reste à retirer
        File.Delete(fiche);
        Directory.Delete(poignee, false);
        return 0;
    }

    // Windows Hello exige un nom de la forme <SID>//<domaine>/<sous-domaine>/<nom>.
    static string NomHello()
    {
        string sid = System.Security.Principal.WindowsIdentity.GetCurrent().User.Value;
        return sid + "//nearfield/humain/" + Guid.NewGuid().ToString("N");
    }

    static CngKey Ouvrir(string poignee)
    {
        string fiche = PoigneeSure(poignee);
        if (!File.Exists(fiche)) throw new ErreurPf(2, "poignee introuvable");
        string[] lignes = File.ReadAllText(fiche, Encoding.UTF8).Split('\n');
        if (lignes.Length < 2) throw new ErreurPf(2, "poignee illisible");
        string fournisseur = lignes[0].Trim(), nom = lignes[1].Trim();
        if (fournisseur != TPM && fournisseur != HELLO) throw new ErreurPf(2, "fournisseur inattendu");
        try { return CngKey.Open(nom, new CngProvider(fournisseur)); }
        catch (CryptographicException e) { throw new ErreurPf(2, "cle introuvable dans Windows : " + e.Message.Trim()); }
    }

    // Point SEC1 non compressé : 04 || X || Y (65 octets), depuis BCRYPT_ECCPUBLIC_BLOB.
    static byte[] Sec1(CngKey cle)
    {
        byte[] blob = cle.Export(CngKeyBlobFormat.EccPublicBlob);
        int taille = BitConverter.ToInt32(blob, 4);
        if (taille != 32 || blob.Length != 8 + 64) throw new ErreurPf(2, "cle publique inattendue");
        byte[] sec1 = new byte[65];
        sec1[0] = 4;
        Buffer.BlockCopy(blob, 8, sec1, 1, 64);
        return sec1;
    }

    static int Signer(string poignee, string raison)
    {
        if (raison != null && (raison.Length > 300 || raison.IndexOf('\0') >= 0))
            throw new ErreurPf(2, "raison refusee");
        byte[] message = LireEntree();
        using (CngKey cle = Ouvrir(poignee))
        {
            if (cle.Provider.Provider == HELLO)
            {
                string texte = string.IsNullOrEmpty(raison) ? "Validation nearfield" : raison;
                cle.SetProperty(new CngProperty("Use Context", Encoding.Unicode.GetBytes(texte + "\0"),
                    CngPropertyOptions.None));
                // La console seulement si elle se voit : celle de la coquille Prismaforge est cachee, et une fenetre
                // cachee comme parent laisserait la demande de Windows Hello hors de vue.
                IntPtr fenetre = GetConsoleWindow();
                if (fenetre == IntPtr.Zero || !IsWindowVisible(fenetre)) fenetre = GetForegroundWindow();
                if (fenetre != IntPtr.Zero)
                    cle.SetProperty(new CngProperty("HWND Handle", BitConverter.GetBytes(fenetre.ToInt64()),
                        CngPropertyOptions.None));
                // ECDsaCng refuse une cle Windows Hello (groupe d'algorithmes qu'il ne reconnait pas) : Windows
                // signe lui-meme l'empreinte SHA-256, en IEEE P1363 (r||s) comme ECDsaCng.
                byte[] empreinte;
                using (var sha = SHA256.Create()) { empreinte = sha.ComputeHash(message); }
                byte[] brute = new byte[64];
                int longueur;
                int etat = NCryptSignHash(cle.Handle, IntPtr.Zero, empreinte, empreinte.Length, brute, brute.Length,
                    out longueur, 0);
                if (etat != 0)
                    throw new ErreurPf(2, "signature refusee par Windows Hello (0x" + etat.ToString("X8") + ")");
                if (longueur != 64) throw new ErreurPf(2, "signature inattendue");
                Sortir(brute);
                return 0;
            }
            using (var ecdsa = new ECDsaCng(cle))
            {
                ecdsa.HashAlgorithm = CngAlgorithm.Sha256;
                byte[] sig = ecdsa.SignData(message);   // IEEE P1363 : r||s, 64 octets
                if (sig.Length != 64) throw new ErreurPf(2, "signature inattendue");
                Sortir(sig);
            }
        }
        return 0;
    }

    static byte[] LireEntree()
    {
        using (Stream entree = Console.OpenStandardInput())
        using (var tampon = new MemoryStream())
        {
            byte[] bloc = new byte[65536];
            int n;
            while ((n = entree.Read(bloc, 0, bloc.Length)) > 0)
            {
                tampon.Write(bloc, 0, n);
                if (tampon.Length > MAX_MESSAGE) throw new ErreurPf(2, "message trop long");
            }
            return tampon.ToArray();
        }
    }

    [DllImport("ncrypt.dll")]
    static extern int NCryptSignHash(Microsoft.Win32.SafeHandles.SafeNCryptKeyHandle cle, IntPtr remplissage,
        byte[] empreinte, int tailleEmpreinte, byte[] signature, int tailleSignature, out int ecrit, int drapeaux);
    [DllImport("kernel32.dll")] static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr fenetre);
}
