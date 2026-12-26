// Draws the app's icon: a dark tile with three session rows. Run by build.sh.
ObjC.import("AppKit");
function run([folder]) {
  const color = (hex) => $.NSColor.colorWithSRGBRedGreenBlueAlpha(
    ...[0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255), 1);
  const shape = (hex, x, y, w, h, r) => {
    color(hex).setFill;
    $.NSBezierPath.bezierPathWithRoundedRectXRadiusYRadius($.NSMakeRect(x, y, w, h), r, r).fill;
  };
  for (const size of [16, 32, 128, 256, 512]) for (const scale of [1, 2]) {
    const px = size * scale, u = px / 1024;
    const image = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
      null, px, px, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
    $.NSGraphicsContext.saveGraphicsState;
    $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(image));
    shape("262626", 100 * u, 100 * u, 824 * u, 824 * u, 185 * u);
    [["fa832e", 380], ["6aabf1", 300], ["8a8a8a", 340]].forEach(([dot, width], i) => {
      const y = (640 - i * 175) * u;
      shape(dot, 250 * u, y, 96 * u, 96 * u, 48 * u);
      shape("ededed", 410 * u, y + 18 * u, width * u, 60 * u, 30 * u);
    });
    $.NSGraphicsContext.restoreGraphicsState;
    const name = `icon_${size}x${size}${scale === 2 ? "@2x" : ""}.png`;
    image.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $()).writeToFileAtomically(`${folder}/${name}`, true);
  }
}
