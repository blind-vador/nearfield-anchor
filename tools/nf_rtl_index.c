/* nf_rtl_index.so (2026-12-12, lib/recepteurs.py) : impose la cle radio a un
 * programme qui ouvre toujours l'index 0 (dec406_scan) ou la premiere cle libre
 * (welle-cli). Charge par LD_PRELOAD, il remplace l'index demande a librtlsdr
 * par NF_RTL_INDEX. Sans NF_RTL_INDEX : rien ne change.
 * Compile : cc -shared -fPIC -O2 -o nf_rtl_index.so nf_rtl_index.c -ldl */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>

typedef struct rtlsdr_dev rtlsdr_dev_t;

int rtlsdr_open(rtlsdr_dev_t **dev, uint32_t index)
{
    static int (*vrai)(rtlsdr_dev_t **, uint32_t);
    const char *voulu = getenv("NF_RTL_INDEX");

    if (!vrai)
        vrai = (int (*)(rtlsdr_dev_t **, uint32_t))dlsym(RTLD_NEXT, "rtlsdr_open");
    if (!vrai)
        return -1;
    if (voulu && *voulu)
        index = (uint32_t)strtoul(voulu, NULL, 10);
    return vrai(dev, index);
}
