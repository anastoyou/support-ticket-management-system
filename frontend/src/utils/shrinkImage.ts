/** Same limit as MAX_IMAGE_SIDE in backend/apps/common/media_processing.py, so no final quality is lost. */
const MAX_SIDE = 1920;
const JPEG_QUALITY = 0.85;
/** Smaller files upload quickly enough as they are. */
const MIN_BYTES = 400 * 1024;

/**
 * Shrinks a large photo before upload: a phone photo goes from several MB to a few hundred KB.
 * Videos, documents, small images and images the browser cannot read are returned unchanged.
 */
export async function shrinkImage(file: File): Promise<File> {
    if (!file.type.startsWith('image/') || /gif|svg/.test(file.type) || file.size < MIN_BYTES) return file;

    const url = URL.createObjectURL(file);
    try {
        const img = new Image();
        await new Promise((resolve, reject) => {
            img.onload = resolve;
            img.onerror = reject;
            img.src = url;
        });

        const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
        const ctx = canvas.getContext('2d');
        if (!ctx) return file;
        ctx.fillStyle = '#fff'; // JPEG has no transparency
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);

        const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY));
        if (!blob || blob.size >= file.size) return file;
        const name = /\.jpe?g$/i.test(file.name) ? file.name : `${file.name.replace(/\.[^.]+$/, '')}.jpg`;
        return new File([blob], name, { type: 'image/jpeg', lastModified: file.lastModified });
    } catch {
        return file;
    } finally {
        URL.revokeObjectURL(url);
    }
}
