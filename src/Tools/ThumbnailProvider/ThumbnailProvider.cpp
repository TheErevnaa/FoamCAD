// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2011 Werner Mayer <wmayer@users.sourceforge.net>        *
 *                                                                         *
 *   This file is part of the FreeCAD CAx development system.              *
 *                                                                         *
 *   This library is free software; you can redistribute it and/or         *
 *   modify it under the terms of the GNU Library General Public           *
 *   License as published by the Free Software Foundation; either          *
 *   version 2 of the License, or (at your option) any later version.      *
 *                                                                         *
 *   This library  is distributed in the hope that it will be useful,      *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of        *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the         *
 *   GNU Library General Public License for more details.                  *
 *                                                                         *
 *   You should have received a copy of the GNU Library General Public     *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/


#pragma warning(disable : 4995)

#include "Common.h"  // first: the shell interfaces ThumbnailProvider.h derives from
#include "ThumbnailProvider.h"

#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <string>
#include <vector>
#include <bcrypt.h>
#include <wincodec.h>
#include <wincodecsdk.h>
#include <zipios++/zipfile.h>
#include <zipios++/zipinputstream.h>
#include <App/FoamCadContentKeys.h>
#pragma comment(lib, "WindowsCodecs.lib")
#pragma comment(lib, "bcrypt.lib")

// FoamCAD (FoamMesh hand-off F10): a .foamcad saved by FoamCAD is the encrypted container (layout in
// App/Document.cpp: 28-byte header "FOAMCAD\0", version, flags, keyId, nonce; AES-256-GCM body; 16-byte tag; the
// header is the associated data). The thumbnail is read from the decrypted archive, with the key table the core uses
// (App/FoamCadContentKeys.h). AES-GCM here is Windows CNG (bcrypt), so the DLL needs no OpenSSL. A file that fails
// the tag shows no thumbnail.
namespace
{
constexpr char containerMagic[8] = {'F', 'O', 'A', 'M', 'C', 'A', 'D', '\0'};
constexpr std::size_t containerHeaderBytes = 28;
constexpr std::size_t containerNonceBytes = 12;
constexpr std::size_t containerTagBytes = 16;

std::vector<unsigned char> fromBase64(const char* text)
{
    std::vector<unsigned char> out;
    unsigned int buffer = 0;
    int bits = 0;
    for (; text && *text && *text != '='; ++text) {
        const char c = *text;
        int v = -1;
        if (c >= 'A' && c <= 'Z') {
            v = c - 'A';
        }
        else if (c >= 'a' && c <= 'z') {
            v = c - 'a' + 26;
        }
        else if (c >= '0' && c <= '9') {
            v = c - '0' + 52;
        }
        else if (c == '+') {
            v = 62;
        }
        else if (c == '/') {
            v = 63;
        }
        if (v < 0) {
            return {};
        }
        buffer = (buffer << 6) | static_cast<unsigned int>(v);
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            out.push_back(static_cast<unsigned char>((buffer >> bits) & 0xFF));
        }
    }
    return out;
}

bool isContainer(const std::string& data)
{
    return data.size() >= sizeof(containerMagic)
        && std::memcmp(data.data(), containerMagic, sizeof(containerMagic)) == 0;
}

// The plain archive of a sealed .foamcad; false when the file is damaged, changed or of an unknown key/version.
bool unsealContainer(const std::string& data, std::string& plain)
{
    if (!isContainer(data) || data.size() < containerHeaderBytes + containerTagBytes) {
        return false;
    }
    const auto* p = reinterpret_cast<const unsigned char*>(data.data());
    const unsigned version = p[8] | (p[9] << 8);
    const std::uint32_t keyId = std::uint32_t(p[12]) | (std::uint32_t(p[13]) << 8) | (std::uint32_t(p[14]) << 16)
        | (std::uint32_t(p[15]) << 24);
    std::vector<unsigned char> key = fromBase64(FoamCadContentKeys::keyBase64(keyId));
    if (version != 1 || key.size() != 32) {
        return false;
    }
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_KEY_HANDLE handle = nullptr;
    bool ok = false;
    if (BCRYPT_SUCCESS(BCryptOpenAlgorithmProvider(&alg, BCRYPT_AES_ALGORITHM, nullptr, 0))
        && BCRYPT_SUCCESS(BCryptSetProperty(alg,
                                            BCRYPT_CHAINING_MODE,
                                            (PUCHAR)BCRYPT_CHAIN_MODE_GCM,
                                            sizeof(BCRYPT_CHAIN_MODE_GCM),
                                            0))
        && BCRYPT_SUCCESS(
            BCryptGenerateSymmetricKey(alg, &handle, nullptr, 0, key.data(), (ULONG)key.size(), 0))) {
        BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO info;
        BCRYPT_INIT_AUTH_MODE_INFO(info);
        info.pbNonce = const_cast<PUCHAR>(p + 16);
        info.cbNonce = (ULONG)containerNonceBytes;
        info.pbAuthData = const_cast<PUCHAR>(p);
        info.cbAuthData = (ULONG)containerHeaderBytes;
        info.pbTag = const_cast<PUCHAR>(p + data.size() - containerTagBytes);
        info.cbTag = (ULONG)containerTagBytes;
        const ULONG size = (ULONG)(data.size() - containerHeaderBytes - containerTagBytes);
        plain.assign(size, '\0');
        ULONG written = 0;
        ok = BCRYPT_SUCCESS(BCryptDecrypt(handle,
                                          const_cast<PUCHAR>(p + containerHeaderBytes),
                                          size,
                                          &info,
                                          nullptr,
                                          0,
                                          size ? reinterpret_cast<PUCHAR>(&plain[0]) : nullptr,
                                          size,
                                          &written,
                                          0))
            && written == size;
    }
    SecureZeroMemory(key.data(), key.size());
    if (handle) {
        BCryptDestroyKey(handle);
    }
    if (alg) {
        BCryptCloseAlgorithmProvider(alg, 0);
    }
    if (!ok) {
        plain.clear();
    }
    return ok;
}
}  // namespace

// The functions
// * CreateStreamOnResource
// * LoadBitmapFromStream
// * CreateHBITMAP
// are taken from https://faithlife.codes/blog/2008/09/displaying_a_splash_screen_with_c_part_i/
// The code is released under an MIT-style license

// Creates a stream object initialized with the data from an executable resource.
IStream* CreateStreamOnResource(void* buffer, size_t length)
{
    // initialize return value
    IStream* ipStream = NULL;

    // allocate memory to hold the resource data
    HGLOBAL hgblResourceData = GlobalAlloc(GMEM_MOVEABLE, length);
    if (hgblResourceData == NULL) {
        goto Return;
    }

    // get a pointer to the allocated memory
    LPVOID pvResourceData = GlobalLock(hgblResourceData);
    if (pvResourceData == NULL) {
        goto FreeData;
    }

    // copy the data from the resource to the new memory block
    CopyMemory(pvResourceData, buffer, length);
    GlobalUnlock(hgblResourceData);

    // create a stream on the HGLOBAL containing the data

    if (SUCCEEDED(CreateStreamOnHGlobal(hgblResourceData, TRUE, &ipStream))) {
        goto Return;
    }

FreeData:
    // couldn't create stream; free the memory

    GlobalFree(hgblResourceData);

Return:
    // no need to unlock or free the resource
    return ipStream;
}

IWICBitmapSource* LoadBitmapFromStream(IStream* ipImageStream)
{
    // initialize return value
    IWICBitmapSource* ipBitmap = NULL;

    // load WIC's PNG decoder
    IWICBitmapDecoder* ipDecoder = NULL;
    if (FAILED(CoCreateInstance(
            CLSID_WICPngDecoder,
            NULL,
            CLSCTX_INPROC_SERVER,
            __uuidof(ipDecoder),
            reinterpret_cast<void**>(&ipDecoder)
        ))) {
        goto Return;
    }

    // load the PNG
    if (FAILED(ipDecoder->Initialize(ipImageStream, WICDecodeMetadataCacheOnLoad))) {
        goto ReleaseDecoder;
    }

    // check for the presence of the first frame in the bitmap
    UINT nFrameCount = 0;
    if (FAILED(ipDecoder->GetFrameCount(&nFrameCount)) || nFrameCount != 1) {
        goto ReleaseDecoder;
    }

    // load the first frame (i.e., the image)
    IWICBitmapFrameDecode* ipFrame = NULL;
    if (FAILED(ipDecoder->GetFrame(0, &ipFrame))) {
        goto ReleaseDecoder;
    }

    // convert the image to 32bpp BGRA format with pre-multiplied alpha
    //   (it may not be stored in that format natively in the PNG resource,
    //   but we need this format to create the DIB to use on-screen)
    WICConvertBitmapSource(GUID_WICPixelFormat32bppPBGRA, ipFrame, &ipBitmap);
    ipFrame->Release();

ReleaseDecoder:
    ipDecoder->Release();
Return:
    return ipBitmap;
}

HBITMAP CreateHBITMAP(IWICBitmapSource* ipBitmap)
{
    // initialize return value
    HBITMAP hbmp = NULL;

    // get image attributes and check for valid image
    UINT width = 0;
    UINT height = 0;
    if (FAILED(ipBitmap->GetSize(&width, &height)) || width == 0 || height == 0) {
        goto Return;
    }

    // prepare structure giving bitmap information (negative height indicates a top-down DIB)
    BITMAPINFO bminfo;
    ZeroMemory(&bminfo, sizeof(bminfo));
    bminfo.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bminfo.bmiHeader.biWidth = width;
    bminfo.bmiHeader.biHeight = -((LONG)height);
    bminfo.bmiHeader.biPlanes = 1;
    bminfo.bmiHeader.biBitCount = 32;
    bminfo.bmiHeader.biCompression = BI_RGB;

    // create a DIB section that can hold the image
    void* pvImageBits = NULL;
    HDC hdcScreen = GetDC(NULL);
    hbmp = CreateDIBSection(hdcScreen, &bminfo, DIB_RGB_COLORS, &pvImageBits, NULL, 0);
    ReleaseDC(NULL, hdcScreen);
    if (hbmp == NULL) {
        goto Return;
    }

    // extract the image into the HBITMAP

    const UINT cbStride = width * 4;
    const UINT cbImage = cbStride * height;
    if (FAILED(ipBitmap->CopyPixels(NULL, cbStride, cbImage, static_cast<BYTE*>(pvImageBits)))) {
        // couldn't extract image; delete HBITMAP

        DeleteObject(hbmp);
        hbmp = NULL;
    }

Return:
    return hbmp;
}

CThumbnailProvider::CThumbnailProvider()
{
    DllAddRef();
    m_cRef = 1;
    m_pSite = NULL;
}


CThumbnailProvider::~CThumbnailProvider()
{
    if (m_pSite) {
        m_pSite->Release();
        m_pSite = NULL;
    }
    DllRelease();
}


STDMETHODIMP CThumbnailProvider::QueryInterface(REFIID riid, void** ppvObject)
{
    static const QITAB qit[] = {
        // QITABENT(CThumbnailProvider, IInitializeWithStream),
        QITABENT(CThumbnailProvider, IInitializeWithFile),
        QITABENT(CThumbnailProvider, IThumbnailProvider),
        QITABENT(CThumbnailProvider, IObjectWithSite),
        {0},
    };
    return QISearch(this, qit, riid, ppvObject);
}


STDMETHODIMP_(ULONG) CThumbnailProvider::AddRef()
{
    LONG cRef = InterlockedIncrement(&m_cRef);
    return (ULONG)cRef;
}


STDMETHODIMP_(ULONG) CThumbnailProvider::Release()
{
    LONG cRef = InterlockedDecrement(&m_cRef);
    if (0 == cRef) {
        delete this;
    }
    return (ULONG)cRef;
}


STDMETHODIMP CThumbnailProvider::Initialize(IStream* pstm, DWORD grfMode)
{
    return S_OK;
}

STDMETHODIMP CThumbnailProvider::Initialize(LPCWSTR pszFilePath, DWORD grfMode)
{
    wcscpy_s(m_szFile, pszFilePath);
    return S_OK;
}

bool CThumbnailProvider::CheckZip() const
{
    // open file and check magic number (PK\x03\x04, or the .foamcad container's "FOAMCAD\0")
    std::ifstream zip(m_szFile, std::ios::in | std::ios::binary);
    char head[sizeof(containerMagic)] = {};
    if (zip.read(head, sizeof(head)) && std::memcmp(head, containerMagic, sizeof(head)) == 0) {
        return true;
    }
    zip.clear();
    zip.seekg(0);
    unsigned char pk[4] = {0x50, 0x4b, 0x03, 0x04};
    for (int i = 0; i < 4; i++) {
        unsigned char c;
        if (!zip.get((char&)c)) {
            return false;
        }
        if (c != pk[i]) {
            return false;
        }
    }

    return true;
}

STDMETHODIMP CThumbnailProvider::GetThumbnail(UINT cx, HBITMAP* phbmp, WTS_ALPHATYPE* pdwAlpha)
{
    try {
        // first make sure we have a zip file but that might still be invalid
        if (!CheckZip()) {
            return NOERROR;
        }

        std::ifstream file(m_szFile, std::ios::in | std::ios::binary);
        std::string archive((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
        if (isContainer(archive)) {
            std::string plain;
            if (!unsealContainer(archive, plain)) {
                return NOERROR;
            }
            archive.swap(plain);
        }
        std::istringstream in(archive, std::ios::in | std::ios::binary);
        zipios::ZipInputStream zipstream(in);
        zipios::ConstEntryPointer entry;
        entry = zipstream.getNextEntry();
        while (entry->isValid() && entry->getName() != "thumbnails/Thumbnail.png") {
            entry = zipstream.getNextEntry();
        }
        if (entry && entry->isValid()) {
            // ok, we have found the file. Now, read it in byte for byte
            std::istream* str = &zipstream;
            std::vector<unsigned char> content;
            unsigned char c;
            while (str->get((char&)c)) {
                content.push_back(c);
            }

            // pass the memory buffer to an IStream to create the bitmap handle
            IStream* stream = CreateStreamOnResource(&(content[0]), content.size());
            if (stream) {
                IWICBitmapSource* bmpSrc = LoadBitmapFromStream(stream);
                stream->Release();
                if (bmpSrc) {
                    *phbmp = CreateHBITMAP(bmpSrc);
                    *pdwAlpha = WTSAT_UNKNOWN;
                    bmpSrc->Release();
                }
            }
        }
    }
    catch (...) {
        // This may happen if the file is corrupted, not a valid zip file
        // or whatever could go wrong
    }

    return NOERROR;
}


STDMETHODIMP CThumbnailProvider::GetSite(REFIID riid, void** ppvSite)
{
    if (m_pSite) {
        return m_pSite->QueryInterface(riid, ppvSite);
    }
    return E_NOINTERFACE;
}


STDMETHODIMP CThumbnailProvider::SetSite(IUnknown* pUnkSite)
{
    if (m_pSite) {
        m_pSite->Release();
        m_pSite = NULL;
    }

    m_pSite = pUnkSite;
    if (m_pSite) {
        m_pSite->AddRef();
    }
    return S_OK;
}


STDAPI CThumbnailProvider_CreateInstance(REFIID riid, void** ppvObject)
{
    *ppvObject = NULL;

    CThumbnailProvider* ptp = new CThumbnailProvider();
    if (!ptp) {
        return E_OUTOFMEMORY;
    }

    HRESULT hr = ptp->QueryInterface(riid, ppvObject);
    ptp->Release();
    return hr;
}
