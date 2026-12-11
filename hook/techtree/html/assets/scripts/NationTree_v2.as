package
{
   import net.wg.gui.lobby.techtree.sub.NationTree;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol55")]
   public dynamic class NationTree_v2 extends NationTree
   {
      
      public function NationTree_v2()
      {
         super();
         this.__setProp_ntGraphics_NationTree_v2_ntGraphics_0();
      }
      
      internal function __setProp_ntGraphics_NationTree_v2_ntGraphics_0() : *
      {
         try
         {
            ntGraphics["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         ntGraphics.UIID = 22282242;
         ntGraphics.arrowRenderer = "NationTreeArrow";
         ntGraphics.inButtonOffset = 8;
         ntGraphics.lineThickness = 1;
         ntGraphics.lockedLineColor = 3881785;
         ntGraphics.next2unlockLineColor = 8421504;
         ntGraphics.outButtonOffset = 8;
         ntGraphics.unlockedLineColor = 8421504;
         try
         {
            ntGraphics["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

